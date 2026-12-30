variable "namespace" {
  type    = string
  default = "dockproof"
}

variable "helm_values_file" {
  type        = string
  description = "Path to a private Helm values file containing managed service endpoints and secrets."
}

resource "kubernetes_namespace" "dockproof" {
  metadata {
    name = var.namespace
  }
}

resource "helm_release" "dockproof" {
  name       = "dockproof"
  namespace  = kubernetes_namespace.dockproof.metadata[0].name
  chart      = "../helm/dockproof"
  values     = [file(var.helm_values_file)]
  atomic     = true
  timeout    = 600
  depends_on = [kubernetes_namespace.dockproof]
}

