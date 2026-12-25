"""Microsoft Graph for inbox-agent: ONE sign-in for everything inbox-agent reads (mail, Teams, meetings, Excel).

inbox-agent is the only agent that talks to Microsoft 365. analyst-agent has no Microsoft sign-in at all.

Auth modes
----------
* delegated (local): device-code sign-in as you (`inbox-agent login`), token cached on disk
  (MS_TOKEN_CACHE_PATH). inbox-agent asks only for the permissions of the sources that are turned on;
  after turning on a new source, run `inbox-agent login` once more.
* app (Azure): client credentials (MS_CLIENT_ID + MS_CLIENT_SECRET), application permissions.

Graph permissions per source (add them to the app registration; see agents/docs/SETUP_LOCAL.md):

| Source              | delegated                                        | application                              |
|---------------------|--------------------------------------------------|------------------------------------------|
| Outlook (always)    | Mail.ReadWrite(.Shared), Mail.Send(.Shared), User.Read | Mail.ReadWrite, Mail.Send          |
| Teams channels      | ChannelMessage.Read.All                          | ChannelMessage.Read.All                  |
| Teams chats         | Chat.Read                                        | Chat.Read.All (protected API)            |
| Meeting transcripts | OnlineMeetings.Read, OnlineMeetingTranscript.Read.All | OnlineMeetingTranscript.Read.All + Teams application access policy |
| Excel intake sheet  | Files.Read.All                                   | Files.Read.All                           |
"""

from __future__ import annotations

import logging

import httpx
import msal

from inbox_agent.config import Settings

log = logging.getLogger(__name__)

GRAPH = "https://graph.microsoft.com/v1.0"
MAIL_SCOPES = ["Mail.ReadWrite", "Mail.ReadWrite.Shared", "Mail.Send", "Mail.Send.Shared", "User.Read"]
CHANNEL_SCOPES = ["ChannelMessage.Read.All"]
CHAT_SCOPES = ["Chat.Read"]
MEETING_SCOPES = ["OnlineMeetings.Read", "OnlineMeetingTranscript.Read.All"]
EXCEL_SCOPES = ["Files.Read.All"]
APP_SCOPES = ["https://graph.microsoft.com/.default"]


def delegated_scopes(s: Settings) -> list[str]:
    """Only the permissions the enabled sources need, so a tenant without admin consent for Teams
    can still run inbox-agent on mail alone."""
    scopes = list(MAIL_SCOPES)
    for enabled, extra in (
        (s.teams_channels_enabled, CHANNEL_SCOPES),
        (s.teams_chats_enabled, CHAT_SCOPES),
        (s.meetings_enabled, MEETING_SCOPES),
        (s.excel_enabled, EXCEL_SCOPES),
    ):
        if enabled:
            scopes += [x for x in extra if x not in scopes]
    return scopes


class GraphError(httpx.HTTPStatusError):
    pass


class GraphClient:
    def __init__(self, settings: Settings, http: httpx.Client | None = None):
        self.s = settings
        self.http = http or httpx.Client(timeout=30)
        self._app = None
        self._cache: msal.SerializableTokenCache | None = None

    # ------------------------------------------------------------------ auth
    @property
    def scopes(self) -> list[str]:
        return delegated_scopes(self.s)

    def _msal_app(self):
        if self._app:
            return self._app
        authority = f"https://login.microsoftonline.com/{self.s.ms_tenant_id}"
        if self.s.ms_auth_mode == "app":
            self._app = msal.ConfidentialClientApplication(
                self.s.ms_client_id, authority=authority, client_credential=self.s.ms_client_secret
            )
        else:
            self._cache = msal.SerializableTokenCache()
            path = self.s.ms_token_cache_path
            if path.exists():
                self._cache.deserialize(path.read_text(encoding="utf-8"))
            self._app = msal.PublicClientApplication(self.s.ms_client_id, authority=authority, token_cache=self._cache)
        return self._app

    def _save_cache(self) -> None:
        if self._cache is not None and self._cache.has_state_changed:
            self.s.ms_token_cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.s.ms_token_cache_path.write_text(self._cache.serialize(), encoding="utf-8")

    def login_interactive(self) -> str:
        """Device-code login (local / delegated mode). Returns the signed-in username."""
        app = self._msal_app()
        flow = app.initiate_device_flow(scopes=self.scopes)
        if "user_code" not in flow:
            raise RuntimeError(f"Could not start device flow: {flow}")
        print(flow["message"])
        result = app.acquire_token_by_device_flow(flow)
        if "access_token" not in result:
            raise RuntimeError(f"Login failed: {result.get('error_description')}")
        self._save_cache()
        return result.get("id_token_claims", {}).get("preferred_username", "?")

    def token(self) -> str:
        app = self._msal_app()
        if self.s.ms_auth_mode == "app":
            result = app.acquire_token_for_client(scopes=APP_SCOPES)
        else:
            accounts = app.get_accounts()
            if not accounts:
                raise RuntimeError("inbox-agent is not signed in to Microsoft. Run: inbox-agent login")
            result = app.acquire_token_silent(self.scopes, account=accounts[0])
            self._save_cache()
            if not result:
                raise RuntimeError(
                    "The Microsoft sign-in does not cover every source that is turned on (new Teams / meetings / "
                    "Excel permissions). Run: inbox-agent login"
                )
        if not result or "access_token" not in result:
            raise RuntimeError(f"Could not get Graph token: {result}")
        return result["access_token"]

    # --------------------------------------------------------------- requests
    def request(self, method: str, path: str, **kw) -> httpx.Response:
        headers = kw.pop("headers", {})
        headers["Authorization"] = f"Bearer {self.token()}"
        url = path if path.startswith("https://") else f"{GRAPH}{path}"  # @odata.nextLink is absolute
        r = self.http.request(method, url, headers=headers, **kw)
        r.raise_for_status()
        return r

    def get_json(self, path: str, **kw) -> dict:
        return self.request("GET", path, **kw).json()

    def get_all(self, path: str, params: dict | None = None, max_pages: int = 10, **kw) -> list[dict]:
        out: list[dict] = []
        url, p = path, params
        for _ in range(max_pages):
            data = self.get_json(url, params=p, **kw)
            out += data.get("value", [])
            url, p = data.get("@odata.nextLink"), None
            if not url:
                break
        return out
