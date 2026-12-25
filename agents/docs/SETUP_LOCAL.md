# Running locally

Prereqs: Python 3.11+, an Entra ID (Azure AD) tenant you can register apps in, a HubSpot account with
super-admin (to create an app), and an Anthropic API key **or** an Azure OpenAI deployment.

## 1. Install

```powershell
cd "C:\Users\HP\Projects\Agentic Development Platform\agents"
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
copy .env.example .env
pytest -q          # should pass
```

## 2. Microsoft Graph app registration (inbox-agent only)

inbox-agent is the only agent that signs in to Microsoft 365, and she uses **one** sign-in for every Microsoft source
(Outlook, Teams channels and chats, meeting transcripts, the Excel intake sheet). analyst-agent needs no Microsoft sign-in.

1. Azure Portal → **Microsoft Entra ID → App registrations → New registration**
   - Name: `inbox-agent` · Supported accounts: *this organizational directory only*.
2. **Authentication** → *Advanced settings* → **Allow public client flows = Yes** (needed for device-code login).
3. **API permissions → Microsoft Graph → Delegated** → **Grant admin consent**:

   | Source (setting) | Delegated permissions |
   |---|---|
   | Outlook (always) | `Mail.ReadWrite`, `Mail.ReadWrite.Shared`, `Mail.Send`, `Mail.Send.Shared`, `User.Read` |
   | Teams channels (`TEAMS_CHANNELS_ENABLED`) | `ChannelMessage.Read.All` |
   | Teams chats (`TEAMS_CHATS_ENABLED`) | `Chat.Read` |
   | Meeting transcripts (`MEETINGS_ENABLED`) | `OnlineMeetings.Read`, `OnlineMeetingTranscript.Read.All` |
   | Excel intake sheet (`EXCEL_ENABLED`) | `Files.Read.All` |

   inbox-agent asks only for the permissions of the sources that are on, so mail works before admin consent for Teams.
4. Copy *Directory (tenant) ID* → `MS_TENANT_ID`, *Application (client) ID* → `MS_CLIENT_ID`.
5. Set `MS_AUTH_MODE=delegated` and `OUTLOOK_MAILBOXES=you@platform.example,support@platform.example`.
   Your user must have **Full Access** to the support mailbox (Exchange admin center → mailbox → delegation).
6. `inbox-agent login` and follow the code prompt. The token is cached in `data/` (git-ignored).
   **After turning on a new source, run `inbox-agent login` again** so the sign-in covers its permission.

### Finding the IDs for Teams and Excel

- `TEAMS_INTAKE_CHANNELS` = `teamId/channelId`: in Teams, channel ⋯ → *Get link to channel*; `groupId=` is the team id,
  the `19:…@thread.tacv2` part is the channel id. For a "Send to intake" message action, build a Power Automate flow that
  copies a message into this channel.
- `MEETINGS_ORGANIZERS`: UPNs of the people whose meeting transcripts inbox-agent reads (transcription must be on in those meetings).
  Verify the transcript endpoint (`getAllTranscripts`) against your tenant; it is marked ✏️ in `src/inbox_agent/sources/teams.py`.
- `EXCEL_DRIVE_ID`, `EXCEL_ITEM_ID`, `EXCEL_TABLE`: the workbook must contain an Excel **table** (Insert → Table). Find the ids
  with Graph Explorer: `GET /sites/{site-id}/drive/root:/path/to/file.xlsx` → `parentReference.driveId` and `id`.
  Set the column names in `EXCEL_COL_*`.

### Moving from the old analyst-agent intake settings

If your `.env` still has analyst-agent's intake settings, rename them (analyst-agent ignores them now):
`ANA_TEAMS_ENABLED` → `TEAMS_CHANNELS_ENABLED`, `ANA_TEAMS_INTAKE_CHANNELS` → `TEAMS_INTAKE_CHANNELS`,
`ANA_TEAMS_LOOKBACK_HOURS` → `TEAMS_LOOKBACK_HOURS`, `ANA_MEETINGS_*` → `MEETINGS_*`, `ANA_EXCEL_*` → `EXCEL_*`.
Delete `ANA_MS_CLIENT_ID`, `ANA_MS_CLIENT_SECRET`, `ANA_EMAIL_*`, `ANA_IRIS_*`, `ANA_TEAMS_POST_ENABLED`, `ANA_TEAMS_ASK_CHANNEL`
and the file `data/ana_msal_token_cache.json`. The "Send to analyst-agent" Outlook category is no longer used: requests reach analyst-agent
through Agentic Development Platform > Triage.

## 3. HubSpot app (access token)

HubSpot stopped allowing new *legacy private apps* after 26 Oct 2026. Use one of:

**A. Existing legacy private app** (if you already have one): HubSpot → **Development → Legacy apps** → your app
→ **Scopes**: add `conversations.read`, `conversations.write`, `crm.objects.contacts.read` → **Auth** tab →
**Show token → Copy**.

**B. New app on the HubSpot developer platform** (static token, private to this account):

```powershell
npm install -g @hubspot/cli@latest
hs account auth                 # pick the Platform account
hs project create               # base contents: App · distribution: private · auth: static
```

Edit `src/app/app-hsmeta.json` in the generated project so `config` contains:

```json
"name": "inbox-agent",
"distribution": "private",
"auth": {
  "type": "static",
  "requiredScopes": ["conversations.read", "conversations.write", "crm.objects.contacts.read"],
  "optionalScopes": [],
  "conditionallyRequiredScopes": []
}
```
(remove `redirectUrls` if present), then:

```powershell
hs project upload
```

HubSpot → **Development → Projects** → your project → the app → **Distribution** → **Install now**.
Then copy the access token from the app's **Auth** tab.

**Then set in `.env`:**

```
HUBSPOT_ENABLED=true
HUBSPOT_ACCESS_TOKEN=<token>
HUBSPOT_SENDER_ACTOR_ID=A-<your HubSpot user id>
HUBSPOT_INBOX_IDS=          # blank = all inboxes
```

Find inbox ids (optional, to limit to e.g. the support inbox):

```powershell
$h = @{ Authorization = "Bearer $env:HUBSPOT_ACCESS_TOKEN" }
(Invoke-RestMethod https://api.hubapi.com/conversations/v3/conversations/inboxes -Headers $h).results | Select id, name
```

If you only want Outlook for now: `HUBSPOT_ENABLED=false`.

## 4. LLM

- Anthropic: `LLM_PROVIDER=anthropic`, `ANTHROPIC_API_KEY=...`, `ANTHROPIC_MODEL=` (check the current model list at docs.claude.com).
- Azure OpenAI: `LLM_PROVIDER=azure_openai`, plus endpoint, key and deployment name. To let analyst-agent read attached screenshots the deployment must accept images (a GPT-4o class model); documents work with any deployment.
- Attached files need no extra setup locally: `pip install -e ".[dev]"` brings the readers (pypdf, python-docx, openpyxl) and Agentic Development Platform keeps the files in `agentic_development_platform/api/data/attachments`.

## 5. Edit the prompts

Review `prompts/triage.md` (how inbox-agent sorts) and fill in every `[PLACEHOLDER]` in `prompts/system_prompt.md`,
`prompts/drafting_guidelines.md`, `prompts/knowledge_base.md` (how inbox-agent writes the drafts you ask for).

## 6. Try it

```powershell
inbox-agent run --dry-run    # prints how each item would be sorted; stores and pushes nothing
..\scripts\dev.ps1 up        # inbox-agent, analyst-agent and Agentic Development Platform with matching keys (inbox-agent pushes to http://localhost:8100)
inbox-agent run              # or wait for the background run: requests and emails appear in Agentic Development Platform > Triage
inbox-agent items            # what inbox-agent read, and its Agentic Development Platform id
inbox-agent draft <item>     # same as Draft reply in Triage; the draft waits in Approvals
inbox-agent approve <id>     # send one (or approve it in Agentic Development Platform > Approvals)
```

inbox-agent never drafts on her own: a reply is written only when you click **Draft reply** in Triage (or run `inbox-agent draft`).
Optional local API: `inbox-agent serve` → http://localhost:8000/docs (send header `X-API-Key`).
