# Budget stack (AZURE.md): applied once, BEFORE the main stack, and kept when the main
# stack is destroyed. A subscription-wide monthly budget with e-mail alerts at 50 % and
# 100 % of actual cost and 100 % of forecast cost. Alerts only: Azure budgets do not stop
# resources.

terraform {
  required_version = ">= 1.9"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 5.16"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.14"
    }
  }
}

provider "azurerm" {
  features {}
  subscription_id = var.subscription_id
}

variable "subscription_id" {
  description = "Azure subscription id (az account show --query id -o tsv)."
  type        = string
}

variable "budget_amount" {
  description = "Monthly budget in the billing currency (EUR for a German billing account, USD for a US one)."
  type        = number
  validation {
    condition     = var.budget_amount > 0 && var.budget_amount <= 100
    error_message = "budget_amount must be between 0 and 100."
  }
}

variable "alert_email" {
  description = "E-mail address for the budget alerts."
  type        = string
  sensitive   = true
}

# Budgets must start on the first day of a month; fixed at first apply.
resource "time_static" "start" {}

resource "azurerm_consumption_budget_subscription" "this" {
  name            = "register-rag-eval-monthly"
  subscription_id = "/subscriptions/${var.subscription_id}"
  amount          = var.budget_amount
  time_grain      = "Monthly"

  time_period {
    start_date = formatdate("YYYY-MM-01'T'00:00:00'Z'", time_static.start.rfc3339)
  }

  notification {
    enabled        = true
    threshold      = 50
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_emails = [var.alert_email]
  }

  notification {
    enabled        = true
    threshold      = 100
    threshold_type = "Actual"
    operator       = "GreaterThan"
    contact_emails = [var.alert_email]
  }

  notification {
    enabled        = true
    threshold      = 100
    threshold_type = "Forecasted"
    operator       = "GreaterThan"
    contact_emails = [var.alert_email]
  }

  lifecycle {
    ignore_changes = [time_period]
  }
}

output "budget_id" {
  value = azurerm_consumption_budget_subscription.this.id
}
