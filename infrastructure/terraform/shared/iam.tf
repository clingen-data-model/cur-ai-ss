# Who may administer the project. Each binding is authoritative for its role:
# an apply sets the role's members to exactly this list, so an owner, editor
# or viewer added by hand in the console is removed on the next apply. Change
# the lists here, not in the console.
#
# Owners were cut to two on 2026-12-03; three of the others kept read access
# as viewers, and bloemend's access was removed.
# Every Google-managed service agent the project's APIs grant themselves keeps
# its own role binding, which these resources leave alone.

locals {
  owners = [
    "user:bblanken@broadinstitute.org",
    "user:lbabb@broadinstitute.org",
  ]

  viewers = [
    "user:kferrite@broadinstitute.org",
    "user:msolomon@broadinstitute.org",
    "user:proberts@broadinstitute.org",
  ]
}

resource "google_project_iam_binding" "owners" {
  project = data.google_project.project.project_id
  role    = "roles/owner"
  members = local.owners
}

# No person holds Editor. The one member is the Google APIs service agent,
# which Google grants Editor in every project and which managed services
# (instance groups, deployments) act through; removing it breaks them.
resource "google_project_iam_binding" "editors" {
  project = data.google_project.project.project_id
  role    = "roles/editor"
  members = [
    "serviceAccount:${data.google_project.project.number}@cloudservices.gserviceaccount.com",
  ]
}

resource "google_project_iam_binding" "viewers" {
  project = data.google_project.project.project_id
  role    = "roles/viewer"
  members = local.viewers
}
