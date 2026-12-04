# The APIs the project uses. Terraform keeps these enabled; it does not turn
# off an API that is missing from the list, so a new one enabled by hand stays
# on until someone disables it (`gcloud services disable`) or adds it here.
#
# Disabled on 2026-12-03 as unused (no resources, and no calls in 30 days but
# Broad's security scanners listing what was there): analyticshub, bigquery,
# bigqueryconnection, bigquerydatapolicy, bigquerydatatransfer,
# bigquerymigration, bigqueryreservation, bigquerystorage, cloudapis (an
# umbrella that only lists other APIs), cloudtrace, containerregistry
# (deprecated; images are in Artifact Registry), dataform, dataplex,
# datastore, sql-component, telemetry.

locals {
  services = toset([
    # The VM, its disk, address and firewall; IAP for SSH; OS Login.
    "compute.googleapis.com",
    "iap.googleapis.com",
    "oslogin.googleapis.com",
    # The pdf-parsing service on Cloud Run GPUs, its images and their builds
    # (Cloud Build requires Pub/Sub, which it publishes build status to).
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "pubsub.googleapis.com",
    # The parsing exchange, build and terraform-state buckets.
    "storage.googleapis.com",
    "storage-api.googleapis.com",
    "storage-component.googleapis.com",
    # Secrets read by the deploy; the worker signing URLs as its own service
    # account; GitHub Actions' workload identity federation for image builds.
    "secretmanager.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "sts.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "serviceusage.googleapis.com",
    "servicemanagement.googleapis.com",
    # Broad's security tooling (Security Command Center, the scanners and
    # compliance checks): enabled for it, not by this project.
    "cloudsecuritycompliance.googleapis.com",
    "containeranalysis.googleapis.com",
    "containerthreatdetection.googleapis.com",
    "notebooksecurityscanner.googleapis.com",
    "websecurityscanner.googleapis.com",
  ])
}

resource "google_project_service" "used" {
  for_each = local.services
  project  = data.google_project.project.project_id
  service  = each.value

  # Taking an API out of the list stops managing it; it is turned off with
  # gcloud, deliberately, after checking nothing uses it.
  disable_on_destroy         = false
  disable_dependent_services = false
}

# The Compute Engine default service account is disabled. Nothing runs as it:
# the VM has dev-caa, the Cloud Run service pdf-parsing and the image builds
# pdf-parsing-builder. It had no project roles before this either; disabling
# it means a VM or service created without naming an account fails rather
# than quietly getting one. Destroying this resource enables it again.
resource "google_project_default_service_accounts" "default" {
  project = data.google_project.project.project_id
  action  = "DISABLE"
}
