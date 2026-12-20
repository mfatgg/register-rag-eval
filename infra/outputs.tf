# Endpoints and names only; no keys (key auth is disabled).

output "resource_group" {
  value = azurerm_resource_group.this.name
}

output "AZURE_OPENAI_ENDPOINT" {
  value = azurerm_cognitive_account.openai.endpoint
}

output "AZURE_SEARCH_ENDPOINT" {
  value = "https://${azurerm_search_service.this.name}.search.windows.net"
}

output "registry" {
  value = azurerm_container_registry.this.name
}

output "image" {
  value = "${azurerm_container_registry.this.login_server}/${var.image_name}:${var.image_tag}"
}

output "job" {
  value = one(azurerm_container_app_job.eval[*].name)
}
