packer {
  required_plugins {
    qemu = {
      version = ">= 1.1.0"
      source  = "github.com/hashicorp/qemu"
    }
  }
}

# The OS layer of the VM image: Ubuntu packages, gh, Tailscale, Node.js, Chrome and uv (scripts/provision-os.sh).
# packer/ai-vm.pkr.hcl starts from a copy of this image and adds the agent CLIs and services. vm.sh build rebuilds this
# layer only when its inputs change or it is older than GOOBER_OS_MAX_AGE_DAYS, so a normal rebuild skips it.
# This image is never booted by vm.sh up: aiuser still has its provisioning sudo here, and the CLI layer's
# finalize step removes it.

# vm.sh build supplies these (PKR_VAR_*) from the key it keeps in ~/.config/goober/vm_ed25519 (#36).
variable "ssh_public_key" {
  type        = string
  description = "Ed25519 public key that may log in to the VM."

  validation {
    condition     = can(regex("^ssh-ed25519 [A-Za-z0-9+/]{68}( .*)?$", trimspace(var.ssh_public_key)))
    error_message = "The ssh_public_key must be one Ed25519 public key (ssh-ed25519 and a 68-character blob)."
  }
}

variable "ssh_private_key_file" {
  type        = string
  description = "Absolute path to the matching private key, outside the repository."

  validation {
    condition     = startswith(var.ssh_private_key_file, "/") && fileexists(var.ssh_private_key_file)
    error_message = "The ssh_private_key_file must be an existing absolute path."
  }
}

variable "dev_admin" {
  type        = bool
  default     = false
  description = "Add goober-admin (key-only SSH, sudo) for development. aiuser never keeps sudo."
}

source "qemu" "ai_os" {
  # Ubuntu's minimal cloud image (#61): same Ubuntu and apt, about 380 fewer packages than the server image.
  iso_url          = "https://cloud-images.ubuntu.com/minimal/releases/noble/release/ubuntu-24.04-minimal-cloudimg-amd64.img"
  iso_checksum     = "file:https://cloud-images.ubuntu.com/minimal/releases/noble/release/SHA256SUMS"
  disk_image       = true
  output_directory = "../images/os"
  vm_name          = "os-ai.qcow2"
  disk_size        = "35G"
  format           = "qcow2"
  accelerator      = "kvm"
  memory           = 6144
  cpus             = 4
  headless         = true
  qemuargs         = [["-cpu", "host"]]
  # Trimmed but not compressed: this is a local intermediate, and compressing it would only slow both builds down.
  disk_discard       = "unmap"
  disk_detect_zeroes = "unmap"

  # The CLI layer boots this disk again with the same instance-id, so cloud-init does not redo its per-instance setup.
  cd_content = {
    "user-data" = templatefile("${path.root}/cloud-init/user-data.tftpl", {
      ssh_public_key = trimspace(var.ssh_public_key)
      dev_admin      = var.dev_admin
    })
    "meta-data" = "instance-id: goober-ai-orchestrator\n"
  }
  cd_label  = "cidata"
  boot_wait = "0s"

  ssh_username         = "aiuser"
  ssh_private_key_file = var.ssh_private_key_file
  ssh_timeout          = "5m"
  shutdown_command     = "sudo sh -c 'sync; fstrim -av || true; shutdown -P now'"
  shutdown_timeout     = "5m"
}

build {
  sources = ["source.qemu.ai_os"]

  provisioner "shell" {
    script = "../scripts/provision-os.sh"
  }
}
