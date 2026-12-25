// Agentic Development Platform – Azure infrastructure (deploy with `azd up`, see docs/DEPLOY_AZURE.md)
// Creates: Log Analytics, Container Apps env, ACR, Key Vault, Storage (Tables + a private Blob container for request attachments), a user-assigned managed
// identity, and five Container Apps in one environment:
//   ca-inbox-agent    inbox-agent  (agents/, `inbox-agent serve`, :8000, external ingress)
//   ca-ana            analyst-agent   (agents/, `analyst-agent serve`, :8001, internal only)
//   ca-dita           data-agent  (agents/, `data-agent serve`, :8002, internal only)
//   ca-factory-api    Agentic Development Platform API (agentic_development_platform/api, :8100, internal only)
//   ca-factory-web    Agentic Development Platform web (agentic_development_platform/web, :3000, external ingress)
targetScope = 'resourceGroup'

@description('azd environment name, used for naming')
param environmentName string
param location string = resourceGroup().location

@description('Non-secret app settings')
param llmProvider string = 'anthropic'
param anthropicModel string = 'claude-sonnet-5-5'
param azureOpenAiEndpoint string = ''
param azureOpenAiDeployment string = ''
param msTenantId string = ''
param msClientId string = ''
param outlookMailboxes string = ''
param hubspotInboxIds string = ''
param hubspotSenderActorId string = ''
param pollIntervalMinutes string = '5'

@description('inbox-agent: Teams, meetings (non-secret). Turn the sources on in Agentic Development Platform > Settings.')
param teamsIntakeChannels string = ''
param teamsChatsUser string = ''
param meetingsOrganizers string = ''

@description('analyst-agent (analyst agent) non-secret settings. analyst-agent has no Microsoft sign-in; Azure DevOps uses the ana-ado-pat secret.')
@allowed([ 'local', 'azure_devops' ])
param anaWorkitemsProvider string = 'local'
param anaAdoOrgUrl string = ''
param anaAdoProject string = ''

@description('data-agent (data engineer agent). Database names, e.g. product,reporting_store,data_warehouse. Each database needs its logins as Key Vault secrets listed in ditaDbSecrets.')
param ditaDatabases string = ''
@description('Deprecated and ignored: data-agent has read-only access and never applies changes. Kept so existing parameter files still deploy.')
param ditaApplyEnabled string = 'false'
@description('data-agent database logins (secrets, from Key Vault): [{ name: "dita-db-product-read-url", env: "DITA_DB_PRODUCT_READ_URL" }, ...]. Kinds and descriptions are plain env vars: ditaExtraEnv.')
param ditaDbSecrets array = []
@description('data-agent non-secret per-database settings: [{ name: "DITA_DB_PRODUCT_KIND", value: "postgres" }, { name: "DITA_DB_PRODUCT_DESCRIPTION", value: "..." }, ...]')
param ditaExtraEnv array = []

@description('Images set by azd deploy; placeholders on first provision')
param irisImage string = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'
param anaImage string = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'
param ditaImage string = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'
param factoryApiImage string = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'
param factoryWebImage string = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'

var token = toLower(uniqueString(subscription().id, resourceGroup().id, environmentName))
var kvName = 'kv-inbox-${take(token, 13)}'
var tags = { 'azd-env-name': environmentName }

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-${token}'
  location: location
  tags: tags
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-inboxagent-${token}'
  location: location
  tags: tags
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'acrinbox${token}'
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: kvName
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'stinbox${take(token, 16)}'
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: { minimumTlsVersion: 'TLS1_2', allowBlobPublicAccess: false }
}

// Files attached to requests in Agentic Development Platform (images, txt, csv, pdf, docx, xlsx; 2 MB each). Private container, no public access.
// The factory API creates nothing here itself: the container and the 90-day cleanup rule are made by this file.
resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource attachmentsContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: 'attachments'
  properties: { publicAccess: 'None' }
}

// Files of requests nobody touches are deleted after 90 days (the request itself stays; its file notes stay on it).
resource attachmentsLifecycle 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          name: 'delete-old-attachments'
          enabled: true
          type: 'Lifecycle'
          definition: {
            filters: { blobTypes: [ 'blockBlob' ], prefixMatch: [ 'attachments/' ] }
            actions: { baseBlob: { delete: { daysAfterModificationGreaterThan: 90 } } }
          }
        }
      ]
    }
  }
}

// ---- Role assignments for the managed identity ----
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  kvSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  tableDataContributor: '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
  blobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
}

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: acr
  name: guid(acr.id, identity.id, roles.acrPull)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
  }
}

resource kvRead 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: kv
  name: guid(kv.id, identity.id, roles.kvSecretsUser)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.kvSecretsUser)
  }
}

resource tableRw 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage
  name: guid(storage.id, identity.id, roles.tableDataContributor)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.tableDataContributor)
  }
}

// Agentic Development Platform API reads and writes the attachments container with the same identity (Storage Blob Data Contributor).
resource blobRw 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage
  name: guid(storage.id, identity.id, roles.blobDataContributor)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobDataContributor)
  }
}

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: 'cae-inbox-${token}'
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

// ---- Secrets: all read from Key Vault. Create them BEFORE the first deploy (see docs/DEPLOY_AZURE.md). ----
// Shared by inbox-agent and analyst-agent
var agentKvSecrets = [
  { name: 'anthropic-api-key', env: 'ANTHROPIC_API_KEY' }
  { name: 'azure-openai-api-key', env: 'AZURE_OPENAI_API_KEY' }
  { name: 'api-key', env: 'API_KEY' }
]
// inbox-agent only: she is the only agent with a Microsoft sign-in, and the only one that pushes to Agentic Development Platform
var irisKvSecrets = [
  { name: 'ms-client-secret', env: 'MS_CLIENT_SECRET' }
  { name: 'hubspot-access-token', env: 'HUBSPOT_ACCESS_TOKEN' }
  { name: 'factory-intake-api-key', env: 'FACTORY_INTAKE_API_KEY' }
]
// analyst-agent only
var anaKvSecrets = [
  { name: 'ana-api-key', env: 'ANA_API_KEY' }
  { name: 'ana-ado-pat', env: 'ANA_ADO_PAT' }
]
// data-agent only: her own API key, the intake key (to report code bugs to Agentic Development Platform Triage), and the database logins
var ditaKvSecrets = [
  { name: 'dita-api-key', env: 'DITA_API_KEY' }
  { name: 'factory-intake-api-key', env: 'FACTORY_INTAKE_API_KEY' }
]
// Agentic Development Platform API (it also uses api-key, ana-api-key and dita-api-key to call inbox-agent, analyst-agent and data-agent)
var factoryApiKvSecrets = [
  { name: 'factory-api-key', env: 'FACTORY_API_KEY' }
  { name: 'factory-intake-api-key', env: 'FACTORY_INTAKE_API_KEY' }
  { name: 'factory-database-url', env: 'FACTORY_DATABASE_URL' }
  { name: 'api-key', env: 'FACTORY_IRIS_API_KEY' }
  { name: 'ana-api-key', env: 'FACTORY_ANA_API_KEY' }
  { name: 'dita-api-key', env: 'FACTORY_DITA_API_KEY' }
]
// Agentic Development Platform web
var factoryWebKvSecrets = [
  { name: 'factory-api-key', env: 'FACTORY_API_KEY' }
  { name: 'factory-web-password', env: 'FACTORY_WEB_PASSWORD' }
  { name: 'session-secret', env: 'SESSION_SECRET' }
]

var kvBase = 'https://${kvName}${environment().suffixes.keyvaultDns}/secrets/'
func secretRefs(list array, kvBase string, identityId string) array => map(list, s => {
  name: s.name
  keyVaultUrl: '${kvBase}${s.name}'
  identity: identityId
})
func secretEnv(list array) array => map(list, s => { name: s.env, secretRef: s.name })
// A Container App lists each secret once, even when two env vars read it.
func uniqueSecretRefs(list array, kvBase string, identityId string) array => secretRefs(
  map(union(map(list, s => s.name), []), n => { name: n }), kvBase, identityId)

var registries = [ { server: acr.properties.loginServer, identity: identity.id } ]
var userIdentity = {
  type: 'UserAssigned'
  userAssignedIdentities: { '${identity.id}': {} }
}

// Settings both agents read (they share one Settings model and one Table Storage account)
var agentEnv = [
  { name: 'RUN_MODE', value: 'azure' }
  { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
  { name: 'LLM_PROVIDER', value: llmProvider }
  { name: 'ANTHROPIC_MODEL', value: anthropicModel }
  { name: 'AZURE_OPENAI_ENDPOINT', value: azureOpenAiEndpoint }
  { name: 'AZURE_OPENAI_DEPLOYMENT', value: azureOpenAiDeployment }
  { name: 'STORE_BACKEND', value: 'azure_table' }
  { name: 'AZURE_STORAGE_TABLE_ENDPOINT', value: storage.properties.primaryEndpoints.table }
  { name: 'POLL_INTERVAL_MINUTES', value: pollIntervalMinutes }
]

// inbox-agent only: Microsoft 365 (app sign-in), HubSpot, Teams, and where to push requests
var irisEnv = [
  { name: 'MS_AUTH_MODE', value: 'app' }
  { name: 'MS_TENANT_ID', value: msTenantId }
  { name: 'MS_CLIENT_ID', value: msClientId }
  { name: 'OUTLOOK_MAILBOXES', value: outlookMailboxes }
  { name: 'HUBSPOT_INBOX_IDS', value: hubspotInboxIds }
  { name: 'HUBSPOT_SENDER_ACTOR_ID', value: hubspotSenderActorId }
  { name: 'TEAMS_INTAKE_CHANNELS', value: teamsIntakeChannels }
  { name: 'TEAMS_CHATS_USER', value: teamsChatsUser }
  { name: 'MEETINGS_ORGANIZERS', value: meetingsOrganizers }
  // Literal name (not factoryApi.name) to avoid a cycle: the factory API already references inbox-agent.
  { name: 'FACTORY_URL', value: 'http://ca-factory-api' }
]

var anaEnv = [
  { name: 'OUTLOOK_ENABLED', value: 'false' }  // analyst-agent shares the Settings model but never reads Microsoft data
  { name: 'HUBSPOT_ENABLED', value: 'false' }
  { name: 'ANA_WORKITEMS_PROVIDER', value: anaWorkitemsProvider }
  { name: 'ANA_ADO_ORG_URL', value: anaAdoOrgUrl }
  { name: 'ANA_ADO_PROJECT', value: anaAdoProject }
]

var ditaEnv = concat([
  { name: 'OUTLOOK_ENABLED', value: 'false' }  // data-agent shares the Settings model but never reads Microsoft data
  { name: 'HUBSPOT_ENABLED', value: 'false' }
  { name: 'DITA_DATABASES', value: ditaDatabases }
  { name: 'FACTORY_URL', value: 'http://ca-factory-api' }
], ditaExtraEnv)

// ---- inbox-agent (communications agent: reads mail and Teams, pushes to Agentic Development Platform) ----
resource iris 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-inbox-agent'
  location: location
  tags: union(tags, { 'azd-service-name': 'iris' })
  identity: userIdentity
  dependsOn: [ acrPull, kvRead, tableRw ]
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      ingress: { external: true, targetPort: 8000, transport: 'auto' }
      registries: registries
      secrets: secretRefs(concat(agentKvSecrets, irisKvSecrets), kvBase, identity.id)
    }
    template: {
      // Exactly one replica: the in-process scheduler must not run twice.
      scale: { minReplicas: 1, maxReplicas: 1 }
      containers: [
        {
          name: 'inbox-agent'
          image: irisImage
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat(agentEnv, irisEnv, secretEnv(concat(agentKvSecrets, irisKvSecrets)))
          probes: [
            { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 30 }
          ]
        }
      ]
    }
  }
}

// ---- analyst-agent (analyst agent): same image as inbox-agent, runs `analyst-agent serve` ----
resource ana 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-ana'
  location: location
  tags: union(tags, { 'azd-service-name': 'ana' })
  identity: userIdentity
  dependsOn: [ acrPull, kvRead, tableRw ]
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      // Internal only: reached by the Agentic Development Platform API inside the environment. allowInsecure lets it call
      // http://ca-ana without a 301 redirect to https (httpx does not follow redirects).
      ingress: { external: false, targetPort: 8001, transport: 'auto', allowInsecure: true }
      registries: registries
      secrets: secretRefs(concat(agentKvSecrets, anaKvSecrets), kvBase, identity.id)
    }
    template: {
      // Exactly one replica: the in-process scheduler must not run twice.
      scale: { minReplicas: 1, maxReplicas: 1 }
      containers: [
        {
          name: 'ana'
          image: anaImage
          command: [ 'analyst-agent' ]
          args: [ 'serve', '--host', '0.0.0.0', '--port', '8001' ]
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat(agentEnv, anaEnv, secretEnv(concat(agentKvSecrets, anaKvSecrets)))
          probes: [
            { type: 'Liveness', httpGet: { path: '/health', port: 8001 }, periodSeconds: 30 }
          ]
        }
      ]
    }
  }
}

// ---- data-agent (data engineer agent): same image as inbox-agent, runs `data-agent serve` ----
resource dita 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-dita'
  location: location
  tags: union(tags, { 'azd-service-name': 'dita' })
  identity: userIdentity
  dependsOn: [ acrPull, kvRead, tableRw ]
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      // Internal only: reached by the Agentic Development Platform API inside the environment.
      ingress: { external: false, targetPort: 8002, transport: 'auto', allowInsecure: true }
      registries: registries
      secrets: secretRefs(concat(agentKvSecrets, ditaKvSecrets, ditaDbSecrets), kvBase, identity.id)
    }
    template: {
      // Exactly one replica: the in-process scheduler must not run twice.
      scale: { minReplicas: 1, maxReplicas: 1 }
      containers: [
        {
          name: 'dita'
          image: ditaImage
          command: [ 'data-agent' ]
          args: [ 'serve', '--host', '0.0.0.0', '--port', '8002' ]
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat(agentEnv, ditaEnv, secretEnv(concat(agentKvSecrets, ditaKvSecrets, ditaDbSecrets)))
          probes: [
            { type: 'Liveness', httpGet: { path: '/health', port: 8002 }, periodSeconds: 30 }
          ]
        }
      ]
    }
  }
}

// ---- Agentic Development Platform API ----
resource factoryApi 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-factory-api'
  location: location
  tags: union(tags, { 'azd-service-name': 'factory-api' })
  identity: userIdentity
  dependsOn: [ acrPull, kvRead ]
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      // Internal only: the browser never talks to the API, only the web app does. allowInsecure lets the web app
      // call http://ca-factory-api without a redirect (a redirected POST would turn into a GET).
      ingress: { external: false, targetPort: 8100, transport: 'auto', allowInsecure: true }
      registries: registries
      secrets: uniqueSecretRefs(factoryApiKvSecrets, kvBase, identity.id)
    }
    template: {
      scale: { minReplicas: 1, maxReplicas: 1 }
      containers: [
        {
          name: 'factory-api'
          image: factoryApiImage
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat([
            { name: 'FACTORY_MODE', value: 'live' }
            { name: 'FACTORY_AGENTS', value: 'analyst,iris,data' }
            // Attached files live in the private Blob container (not on the container disk, which is wiped on every restart).
            { name: 'FACTORY_FILES_BACKEND', value: 'azure_blob' }
            { name: 'FACTORY_AZURE_BLOB_ENDPOINT', value: storage.properties.primaryEndpoints.blob }
            { name: 'FACTORY_AZURE_BLOB_CONTAINER', value: attachmentsContainer.name }
            { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
            // Apps in the same environment reach each other by name.
            { name: 'FACTORY_ANA_URL', value: 'http://${ana.name}' }
            { name: 'FACTORY_DITA_URL', value: 'http://${dita.name}' }
            // inbox-agent has external ingress (https only), so call it on its https address.
            { name: 'FACTORY_IRIS_URL', value: 'https://${iris.properties.configuration.ingress.fqdn}' }
          ], secretEnv(factoryApiKvSecrets))
          probes: [
            { type: 'Liveness', httpGet: { path: '/health', port: 8100 }, periodSeconds: 30 }
          ]
        }
      ]
    }
  }
}

// ---- Agentic Development Platform web ----
resource factoryWeb 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-factory-web'
  location: location
  tags: union(tags, { 'azd-service-name': 'factory-web' })
  identity: userIdentity
  dependsOn: [ acrPull, kvRead ]
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      ingress: { external: true, targetPort: 3000, transport: 'auto' }
      registries: registries
      secrets: secretRefs(factoryWebKvSecrets, kvBase, identity.id)
    }
    template: {
      scale: { minReplicas: 1, maxReplicas: 2 }
      containers: [
        {
          name: 'factory-web'
          image: factoryWebImage
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat([
            { name: 'FACTORY_API_URL', value: 'http://${factoryApi.name}' }
          ], secretEnv(factoryWebKvSecrets))
        }
      ]
    }
  }
}

output AZURE_CONTAINER_REGISTRY_ENDPOINT string = acr.properties.loginServer
output AZURE_KEY_VAULT_NAME string = kv.name
output SERVICE_IRIS_URI string = 'https://${iris.properties.configuration.ingress.fqdn}'
output SERVICE_FACTORY_WEB_URI string = 'https://${factoryWeb.properties.configuration.ingress.fqdn}'
