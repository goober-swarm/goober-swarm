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

# The machine to build on and for; vm.sh sets these (PKR_VAR_*) to match the host. The guest always has the host's
# architecture, so it runs on the host's CPU: amd64 with KVM on Linux, arm64 with Hypervisor.framework on a Mac (#274).
variable "guest_arch" {
  type        = string
  default     = "amd64"
  description = "Ubuntu's name for the architecture: amd64 or arm64."

  validation {
    condition     = contains(["amd64", "arm64"], var.guest_arch)
    error_message = "The guest_arch must be amd64 or arm64."
  }
}

variable "accelerator" {
  type        = string
  default     = "kvm"
  description = "kvm (Linux), hvf (macOS) or tcg (software emulation: only for tests, many times slower)."
}

variable "firmware" {
  type        = string
  default     = ""
  description = "UEFI firmware file for arm64 (amd64 boots with QEMU's own BIOS)."
}

variable "vm_memory" {
  type    = number
  default = 6144
}

variable "vm_cpus" {
  type    = number
  default = 4
}

variable "boot_timeout" {
  type        = string
  default     = "5m"
  description = "How long the VM may take to answer SSH, and to shut down."
}

locals {
  arm64 = var.guest_arch == "arm64"
  # The host's CPU, as vm.sh up uses: with QEMU's default model some CLIs (agy, opencode, kilo) fail to install or run.
  # Software emulation has no host CPU to pass through.
  cpu = var.accelerator == "tcg" ? "max" : "host"
}

source "qemu" "ai_os" {
  # Ubuntu's minimal cloud image (#61): same Ubuntu and apt, about 380 fewer packages than the server image.
  iso_url          = "https://cloud-images.ubuntu.com/minimal/releases/noble/release/ubuntu-24.04-minimal-cloudimg-${var.guest_arch}.img"
  iso_checksum     = "file:https://cloud-images.ubuntu.com/minimal/releases/noble/release/SHA256SUMS"
  disk_image       = true
  output_directory = "../images/os"
  vm_name          = "os-ai.qcow2"
  disk_size        = "35G"
  format           = "qcow2"
  accelerator      = var.accelerator
  memory           = var.vm_memory
  cpus             = var.vm_cpus
  headless         = true
  qemuargs         = [["-cpu", local.cpu]]
  # arm64 has no PC to imitate: QEMU's "virt" board, UEFI, and a SCSI CD drive for the cloud-init seed.
  qemu_binary     = local.arm64 ? "qemu-system-aarch64" : "qemu-system-x86_64"
  machine_type    = local.arm64 ? "virt" : "pc"
  firmware        = var.firmware
  cdrom_interface = local.arm64 ? "virtio-scsi" : ""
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
  ssh_timeout          = var.boot_timeout
  shutdown_command     = "sudo sh -c 'sync; fstrim -av || true; shutdown -P now'"
  shutdown_timeout     = var.boot_timeout
}

build {
  sources = ["source.qemu.ai_os"]

  # Versions and checksums of everything the script below downloads (#353).
  provisioner "file" {
    source      = "${path.root}/../scripts/pins"
    destination = "/tmp"
  }

  provisioner "shell" {
    script = "../scripts/provision-os.sh"
  }
}
