# register-rag-eval on Azure (PLAN days 12-13, AZURE.md): Azure AI Search (hybrid),
# Azure OpenAI (gpt-6-luna + text-embedding-3-small, Data Zone Standard EU), and a
# Container Apps job that indexes, retrieves, answers and grades. Entra ID only: key
# auth is disabled on Search and OpenAI; the job uses a user-assigned managed identity.
# Apply infra/budget first. Built and evaluated as a demo; not production.

data "azurerm_client_config" "current" {}

resource "random_string" "suffix" {
  length  = 6
  upper   = false
  special = false
}

locals {
  name = "${var.prefix}-${random_string.suffix.result}"
  flat = "${var.prefix}${random_string.suffix.result}"
  tags = { project = "register-rag-eval", purpose = "demo" }
}

resource "azurerm_resource_group" "this" {
  name     = "rg-${local.name}"
  location = var.location
  tags     = local.tags
}

# ---- retrieval -------------------------------------------------------------------------

resource "azurerm_search_service" "this" {
  name                         = "srch-${local.name}"
  resource_group_name          = azurerm_resource_group.this.name
  location                     = azurerm_resource_group.this.location
  sku                          = var.search_sku
  local_authentication_enabled = false
  tags                         = local.tags
}

# ---- models --------------------------------------------------------------------------

resource "azurerm_cognitive_account" "openai" {
  name                  = "oai-${local.name}"
  resource_group_name   = azurerm_resource_group.this.name
  location              = azurerm_resource_group.this.location
  kind                  = "OpenAI"
  sku_name              = "S0"
  custom_subdomain_name = "oai-${local.name}"
  local_auth_enabled    = false
  tags                  = local.tags
}

resource "azurerm_cognitive_deployment" "chat" {
  name                 = var.chat_model.name
  cognitive_account_id = azurerm_cognitive_account.openai.id
  model {
    format  = "OpenAI"
    name    = var.chat_model.name
    version = var.chat_model.version
  }
  sku {
    name     = var.deployment_sku
    capacity = var.chat_model.capacity
  }
}

resource "azurerm_cognitive_deployment" "embed" {
  name                 = var.embed_model.name
  cognitive_account_id = azurerm_cognitive_account.openai.id
  model {
    format  = "OpenAI"
    name    = var.embed_model.name
    version = var.embed_model.version
  }
  sku {
    name     = var.deployment_sku
    capacity = var.embed_model.capacity
  }
  depends_on = [azurerm_cognitive_deployment.chat] # one deployment at a time
}

# ---- job runtime ---------------------------------------------------------------------

resource "azurerm_log_analytics_workspace" "this" {
  name                = "log-${local.name}"
  resource_group_name = azurerm_resource_group.this.name
  location            = azurerm_resource_group.this.location
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = var.log_daily_quota_gb
  tags                = local.tags
}

resource "azurerm_container_app_environment" "this" {
  name                       = "cae-${local.name}"
  resource_group_name        = azurerm_resource_group.this.name
  location                   = azurerm_resource_group.this.location
  logs_destination           = "log-analytics" # azurerm 5.x: required with the workspace id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.this.id
  tags                       = local.tags
}

resource "azurerm_container_registry" "this" {
  name                = "acr${local.flat}"
  resource_group_name = azurerm_resource_group.this.name
  location            = azurerm_resource_group.this.location
  sku                 = "Basic"
  admin_enabled       = false
  tags                = local.tags
}

resource "azurerm_user_assigned_identity" "job" {
  name                = "id-${local.name}-job"
  resource_group_name = azurerm_resource_group.this.name
  location            = azurerm_resource_group.this.location
  tags                = local.tags
}

# ---- roles (data plane; no keys anywhere) ----------------------------------------------

locals {
  job_roles = {
    acr_pull      = { scope = azurerm_container_registry.this.id, role = "AcrPull" }
    openai_user   = { scope = azurerm_cognitive_account.openai.id, role = "Cognitive Services OpenAI User" }
    search_data   = { scope = azurerm_search_service.this.id, role = "Search Index Data Contributor" }
    search_schema = { scope = azurerm_search_service.this.id, role = "Search Service Contributor" }
  }
  user_roles = var.grant_current_user ? {
    openai_user   = local.job_roles.openai_user
    search_data   = local.job_roles.search_data
    search_schema = local.job_roles.search_schema
  } : {}
}

resource "azurerm_role_assignment" "job" {
  for_each             = local.job_roles
  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.job.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "user" {
  for_each             = local.user_roles
  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = data.azurerm_client_config.current.object_id
}

# ---- the job: index -> retrieve -> answer -> grade --------------------------------------

resource "azurerm_container_app_job" "eval" {
  count                        = var.deploy_job ? 1 : 0
  name                         = "job-${local.name}"
  resource_group_name          = azurerm_resource_group.this.name
  location                     = azurerm_resource_group.this.location
  container_app_environment_id = azurerm_container_app_environment.this.id
  replica_timeout_in_seconds   = 1800
  replica_retry_limit          = 0
  tags                         = local.tags

  manual_trigger_config {
    parallelism              = 1
    replica_completion_count = 1
  }

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.job.id]
  }

  registry {
    server   = azurerm_container_registry.this.login_server
    identity = azurerm_user_assigned_identity.job.id
  }

  template {
    container {
      name   = "eval"
      image  = "${azurerm_container_registry.this.login_server}/${var.image_name}:${var.image_tag}"
      cpu    = 0.5
      memory = "1Gi"
      args = concat(
        ["all", "/app/work", "/app/questions.jsonl", "/tmp/out", "--reindex",
        "--max-usd", tostring(var.max_usd)],
        var.run_graph ? ["--graph"] : []
      )

      env {
        name  = "AZURE_CLIENT_ID"
        value = azurerm_user_assigned_identity.job.client_id
      }
      env {
        name  = "AZURE_OPENAI_ENDPOINT"
        value = azurerm_cognitive_account.openai.endpoint
      }
      env {
        name  = "AZURE_SEARCH_ENDPOINT"
        value = "https://${azurerm_search_service.this.name}.search.windows.net"
      }
      env {
        name  = "AZURE_OPENAI_DEPLOYMENT"
        value = azurerm_cognitive_deployment.chat.name
      }
      env {
        name  = "AZURE_OPENAI_EMBED_DEPLOYMENT"
        value = azurerm_cognitive_deployment.embed.name
      }
    }
  }

  depends_on = [azurerm_role_assignment.job]
}
