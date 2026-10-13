# Rotating proxies for the scraping service (apps/scraping-service, docs/DATA_ACQUISITION_TIERS.md 2026-10-12). Each is a small Squid
# server with its own Elastic IP (modules/scraping_proxy); the service takes them in turn, so sites see more than one address.
# Two regions on purpose: different address ranges. Add another region by copying a module block (with its own provider alias).
#
# They are not part of the app: nothing here is reachable except from the app server's Elastic IP and with the password.
# After an apply, put the list in the server's apps/scraping-service/.env:
#   SCRAPING_PROXIES=$(terraform output -raw scraping_proxies)
# Remove them again with:  terraform destroy -target=module.scraping_proxy_east -target=module.scraping_proxy_west

provider "aws" {
  alias  = "west"
  region = "us-west-2"
}

resource "random_password" "scraping_proxy" {
  length  = 32
  special = false
}

locals {
  scraping_proxy_tags = {
    Project     = var.project_name
    Environment = var.environment
    Role        = "scraping-proxy"
  }
}

module "scraping_proxy_east" {
  source       = "./modules/scraping_proxy"
  name         = "${var.project_name}-${var.environment}-proxy-east"
  allowed_cidr = "${aws_eip.app.public_ip}/32"
  password     = random_password.scraping_proxy.result
  tags         = local.scraping_proxy_tags
}

module "scraping_proxy_west" {
  source       = "./modules/scraping_proxy"
  providers    = { aws = aws.west }
  name         = "${var.project_name}-${var.environment}-proxy-west"
  allowed_cidr = "${aws_eip.app.public_ip}/32"
  password     = random_password.scraping_proxy.result
  tags         = local.scraping_proxy_tags
}

output "scraping_proxies" {
  description = "SCRAPING_PROXIES for the scraping service: comma-separated, with the password. Sensitive; read it with `terraform output -raw scraping_proxies`."
  sensitive   = true
  value       = join(",", [for m in [module.scraping_proxy_east, module.scraping_proxy_west] : "http://scraper:${random_password.scraping_proxy.result}@${m.public_ip}:3128"])
}

output "scraping_proxy_ips" {
  description = "The addresses sites will see the scraping service's requests come from."
  value       = [module.scraping_proxy_east.public_ip, module.scraping_proxy_west.public_ip]
}
