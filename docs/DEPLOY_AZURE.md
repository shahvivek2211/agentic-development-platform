# Deploying to Azure

Target: **Azure Container Apps**, one environment with five apps, deployed together with the Azure Developer
CLI (`azd`) **from the repo root** (`infra/main.bicep`, `azure.yaml`):

| App | Source | Ingress | Notes |
|---|---|---|---|
| `ca-inbox-agent` (inbox-agent) | `agents/` | external :8000 | `inbox-agent serve`, 1 replica (in-process scheduler). The only app with Microsoft 365 credentials; pushes to `http://ca-factory-api` |
| `ca-ana` (analyst-agent) | `agents/` (same image) | internal :8001 | `analyst-agent serve`, 1 replica. No Microsoft credentials; Azure DevOps via PAT |
| `ca-dita` (data-agent) | `agents/` (same image) | internal :8002 | `data-agent serve`, 1 replica. No Microsoft credentials; database logins from Key Vault (see section "data-agent") |
| `ca-factory-api` | `agentic_development_platform/api` | internal :8100 | calls inbox-agent and analyst-agent by app name; accepts inbox-agent's pushes on `/api/intake` |
| `ca-factory-web` | `agentic_development_platform/web` | external :3000 | the only thing reviewers open |

Shared: secrets in **Key Vault**, agent state in **Table Storage**, images in **ACR**, logs in **Log Analytics**.

## 1. Switch inbox-agent's Graph sign-in to app-only auth

Delegated device-code login doesn't work unattended in the cloud, so on Azure inbox-agent uses
**application permissions**. (analyst-agent has no Microsoft sign-in at all.)

1. In the same app registration (or a new one): **API permissions → Microsoft Graph → Application** → **Grant admin consent**:
   `Mail.ReadWrite`, `Mail.Send`, plus for each Teams source you turn on: `ChannelMessage.Read.All` (channels),
   `Chat.Read.All` (chats; a protected API: request access from Microsoft first, and set `TEAMS_CHATS_USER`),
   `OnlineMeetingTranscript.Read.All` (meetings; also needs a Teams application access policy for the organizers),
   `Files.Read.All` (Excel sheet).
2. **Certificates & secrets → New client secret** → keep the value for Key Vault (`ms-client-secret`).
3. ⚠️ **Restrict the app to your mailboxes only** (otherwise it can read every mailbox in the tenant):

   ```powershell
   # Exchange Online PowerShell
   New-DistributionGroup -Name "InboxAgentMailboxes" -Type Security -Members you@platform.example,support@platform.example
   New-ApplicationAccessPolicy -AppId <MS_CLIENT_ID> -PolicyScopeGroupId InboxAgentMailboxes `
     -AccessRight RestrictAccess -Description "inbox-agent"
   Test-ApplicationAccessPolicy -Identity you@platform.example -AppId <MS_CLIENT_ID>
   ```
   (Or use the newer Exchange **RBAC for Applications** if your tenant has moved to it.)

## 2. Provision

```powershell
winget install Microsoft.Azd
azd auth login
azd env new platform-prod
azd env set AZURE_LOCATION centralindia
azd env set MS_TENANT_ID <tenant-id>
azd env set MS_CLIENT_ID <client-id>
azd env set OUTLOOK_MAILBOXES "you@platform.example,support@platform.example"
azd env set HUBSPOT_SENDER_ACTOR_ID A-12345678
azd env set LLM_PROVIDER anthropic
# inbox-agent's Teams sources (optional; turn them on in Agentic Development Platform > Settings)
azd env set TEAMS_INTAKE_CHANNELS "<teamId>/<channelId>"
azd env set TEAMS_CHATS_USER you@platform.example
azd env set MEETINGS_ORGANIZERS you@platform.example
# analyst-agent (optional, defaults shown)
azd env set ANA_WORKITEMS_PROVIDER local          # or azure_devops + ANA_ADO_ORG_URL / ANA_ADO_PROJECT
azd provision
```

The first `azd provision` creates the Key Vault but the Container App steps **will fail** because the
secrets don't exist yet. That's expected — add them:

```powershell
$kv = azd env get-value AZURE_KEY_VAULT_NAME
# give yourself write access to secrets once:
az role assignment create --role "Key Vault Secrets Officer" --assignee <your-upn> `
  --scope $(az keyvault show -n $kv --query id -o tsv)

az keyvault secret set --vault-name $kv -n ms-client-secret     --value "<graph client secret>"   # inbox-agent only
az keyvault secret set --vault-name $kv -n hubspot-access-token --value "<pat-...>"                # inbox-agent only
az keyvault secret set --vault-name $kv -n anthropic-api-key    --value "<sk-ant-...>"   # or "unused"
az keyvault secret set --vault-name $kv -n azure-openai-api-key --value "unused"        # or real key
az keyvault secret set --vault-name $kv -n api-key              --value "<long random string>"   # inbox-agent X-API-Key

# analyst-agent
az keyvault secret set --vault-name $kv -n ana-api-key          --value "<long random string>"   # analyst-agent X-API-Key
az keyvault secret set --vault-name $kv -n ana-ado-pat          --value "<Azure DevOps PAT>"    # or "unused" with ANA_WORKITEMS_PROVIDER=local

# Agentic Development Platform
az keyvault secret set --vault-name $kv -n factory-api-key      --value "<long random string>"   # web -> API
az keyvault secret set --vault-name $kv -n factory-intake-api-key --value "<long random string>" # inbox-agent -> API (/api/intake only)
az keyvault secret set --vault-name $kv -n factory-web-password --value "<password reviewers sign in with>"
az keyvault secret set --vault-name $kv -n session-secret       --value "<long random string>"
az keyvault secret set --vault-name $kv -n factory-database-url --value "postgresql+psycopg://user:pass@host:5432/factory"
#   (for a quick trial only: "sqlite:///./data/factory.db" – lost on every restart)
```

analyst-agent on Azure has no Product checkout or local docs folder (`ANA_PRODUCT_REPO_PATH`, `ANA_DOCS_PATHS`), so its plans
only use what it can reach in Azure DevOps. Add more `ANA_*` settings to `anaEnv` in `infra/main.bicep`.

### data-agent: databases and logins

data-agent reaches databases with logins stored in Key Vault, one secret per login (names are yours). Example for Product:

```powershell
az keyvault secret set --vault-name $kv -n dita-api-key              --value "<long random string>"      # data-agent X-API-Key
az keyvault secret set --vault-name $kv -n dita-db-product-read-url     --value "postgresql://dita_ro:...@host:5432/product?sslmode=require"   # READ-ONLY login
```

Then pass them to Bicep in `infra/main.parameters.json` (or `azd env set`): `ditaDatabases` (`product,reporting_store,data_warehouse`),
`ditaDbSecrets` (`[{ "name": "dita-db-product-read-url", "env": "DITA_DB_PRODUCT_READ_URL" }, ...]`) and `ditaExtraEnv`
(`[{ "name": "DITA_DB_PRODUCT_KIND", "value": "postgres" }, ...]`). data-agent only needs READ-ONLY logins: an approved script is handed over
for a person to run, and she never uses a sandbox, staging or change login (`ditaApplyEnabled` is deprecated and ignored).
The Container App must be able to reach the databases (VNet / firewall rules). `dita-api-key` is also needed by Agentic Development Platform
once its data-agent client exists (`FACTORY_DITA_API_KEY`).

Then:

```powershell
azd up        # re-provisions + builds the Docker image + deploys
```

`azd up` prints `SERVICE_IRIS_URI` and `SERVICE_FACTORY_WEB_URI`. Check `GET <iris-uri>/health`, then open the
Agentic Development Platform URL and sign in with `factory-web-password`.

## Attached files: what changes between local and Azure

People can attach images and documents (png, jpg, gif, webp, txt, csv, pdf, docx, xlsx; 2 MB each, 6 per request) when they log a request.
analyst-agent reads them once, when a Human clicks Send to analyst-agent, and plans with her notes; images the reviewer ticks go on the Azure DevOps tickets after approval.
Video is not supported yet. Nothing in the code changes between the two setups, only settings and where the bytes live:

| | Local (your PC) | Azure |
|---|---|---|
| Files | folder `agentic_development_platform/api/data/attachments` (`FACTORY_FILES_BACKEND=local`, `FACTORY_FILES_DIR`) | private Blob container `attachments` (`FACTORY_FILES_BACKEND=azure_blob`) |
| Who can reach them | your Windows account | the managed identity, role **Storage Blob Data Contributor** (no keys, no public access) |
| Agentic Development Platform data (requests, file records, notes) | SQLite file `data/factory.db` | PostgreSQL (`factory-database-url` secret) |
| analyst-agent's data | SQLite `data/analyst_agent.db` | Azure Table Storage |
| Model that looks at images | `ANTHROPIC_API_KEY` (any current Claude model sees images) | same; with `LLM_PROVIDER=azure_openai` the deployment (`AZURE_OPENAI_DEPLOYMENT`) **must be vision-capable** |
| Images on tickets | `ANA_WORKITEMS_PROVIDER=local`: copied to `data/ana_workitems/attachments/<id>/` | `azure_devops`: uploaded to Azure DevOps and linked to the ticket |
| Cleanup | delete the folder | lifecycle rule deletes files after 90 days (the notes stay on the request) |
| Container disk | n/a | not persistent: never use `local` on Azure |

**`infra/main.bicep` already does** (on `azd provision`): the `attachments` container, the 90-day lifecycle rule, the Blob role for the managed
identity, and on the Agentic Development Platform API the settings `FACTORY_FILES_BACKEND=azure_blob`, `FACTORY_AZURE_BLOB_ENDPOINT`,
`FACTORY_AZURE_BLOB_CONTAINER` and `AZURE_CLIENT_ID`.

**You still do, once, before the first upload on Azure:**
1. `azd provision`, then `azd deploy` (the new images carry `azure-storage-blob`, `azure-identity`, `python-multipart`, `pypdf`, `python-docx`, `openpyxl`). Role assignments can take a few minutes to start working.
2. Use a PostgreSQL `factory-database-url` (SQLite on the container disk loses the file records on restart while the blobs remain).
3. `LLM_PROVIDER=azure_openai` only: make sure the deployment accepts images (e.g. a GPT-4o class deployment). If it does not, analyst-agent says "could not read the attached files" and nothing is sent; documents still work.
4. Put images on tickets: `ANA_WORKITEMS_PROVIDER=azure_devops` and a PAT with **Work Items: Read & write** (attachments use the same scope; verify with one test ticket).
5. Smoke test: Log a request with a screenshot and a .txt → Send to analyst-agent → open the plan in Approvals (the files card shows analyst-agent's notes) → approve with the image ticked → the image is on the ticket.

Limits worth knowing: Container Apps and the Next.js proxy accept far more than one 2 MB file per call (the web form uploads one file per request), so no ingress setting needs changing.

## 3. Lock down the API

inbox-agent's approve and draft endpoints can write and send email, so add a second layer beyond `X-API-Key`:
Portal → Container App → **Authentication → Add identity provider → Microsoft**, require authentication,
and restrict to your user.

## 4. Use it

```powershell
$h = @{ "X-API-Key" = "<api-key>" }
Invoke-RestMethod "$uri/pending" -Headers $h
Invoke-RestMethod "$uri/pending/<id>/approve" -Method Post -Headers $h
```

Normally you use Agentic Development Platform instead: Triage (what inbox-agent read) and Approvals (drafts you asked for). inbox-agent
writes a draft only when someone clicks Draft reply there.

## Updating prompts

Prompts are baked into the agents' image. After editing `agents/prompts/**`, run `azd deploy iris`, `azd deploy ana` and `azd deploy dita`.

## Costs (rough)

Container Apps (four apps at 0.5 vCPU, always on) are the main cost; add PostgreSQL if you use it; ACR Basic, Key Vault, Table Storage and Log Analytics
are small. Check with the Azure pricing calculator for your region.
