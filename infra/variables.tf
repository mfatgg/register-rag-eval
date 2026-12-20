variable "subscription_id" {
  description = "Azure subscription id (az account show --query id -o tsv)."
  type        = string
}

variable "location" {
  description = "One region with the chat model and text-embedding-3-small on Data Zone Standard (EU)."
  type        = string
  default     = "swedencentral"
}

variable "prefix" {
  description = "Short lowercase prefix for resource names."
  type        = string
  default     = "rre"
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,7}$", var.prefix))
    error_message = "prefix: 2-8 lowercase letters or digits, starting with a letter."
  }
}

variable "search_sku" {
  description = "Azure AI Search tier: free (one per subscription, 50 MB) or basic (USD 73.73/month)."
  type        = string
  default     = "free"
  validation {
    condition     = contains(["free", "basic"], var.search_sku)
    error_message = "search_sku must be free or basic."
  }
}

variable "deployment_sku" {
  description = "Deployment type for both models; DataZoneStandard keeps processing in the EU data zone."
  type        = string
  default     = "DataZoneStandard"
}

variable "chat_model" {
  description = "Answer model (name and version as in Microsoft's model list). gpt-6-luna (2026-09-22) once the subscription has quota for it; azure_eval.CHAT_USD needs its price."
  type = object({
    name     = string
    version  = string
    capacity = number # thousands of tokens per minute
  })
  default = {
    name     = "gpt-5.4-mini"
    version  = "2026-03-17"
    capacity = 50
  }
}

variable "embed_model" {
  description = "Embedding model for the index and the queries."
  type = object({
    name     = string
    version  = string
    capacity = number
  })
  default = {
    name     = "text-embedding-3-small"
    version  = "1"
    capacity = 100
  }
}

variable "image_name" {
  description = "Repository of the job image in the registry."
  type        = string
  default     = "register-rag-eval"
}

variable "image_tag" {
  description = "Tag of the job image (built with az acr build, see AZURE.md)."
  type        = string
  default     = "v1"
}

variable "run_graph" {
  description = "Also run row D (LangGraph) in the job."
  type        = bool
  default     = false
}

variable "max_usd" {
  description = "Cost cap per answer run inside the job (USD)."
  type        = number
  default     = 0.5
}

variable "grant_current_user" {
  description = "Give the signed-in user data-plane roles, to run azure_eval.py from a laptop."
  type        = bool
  default     = true
}

variable "log_daily_quota_gb" {
  description = "Daily ingestion cap of the Log Analytics workspace (cost guard)."
  type        = number
  default     = 0.1
}

variable "deploy_job" {
  description = "Create the Container Apps job. Azure refuses a job whose image does not exist yet: apply with false first, build the image (az acr build), then apply again with true."
  type        = bool
  default     = true
}
