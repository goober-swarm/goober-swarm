packer {
  required_plugins {
    qemu = {
      version = ">= 1.1.0"
      source  = "github.com/hashicorp/qemu"
    }
  }
}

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

variable "os_image" {
  type        = string
  default     = "../images/os/os-ai.qcow2"
  description = "The OS layer built by packer/os.pkr.hcl (vm.sh build passes its absolute path)."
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

source "qemu" "ai_base" {
  # Starts from a copy of the OS layer (packer/os.pkr.hcl), which vm.sh build makes or reuses first. The copy is a
  # standalone image, not a backing-file chain, so the session overlay and a distributed image depend on one file only.
  iso_url          = var.os_image
  iso_checksum     = "none"
  disk_image       = true
  output_directory = "../images/base"
  vm_name          = "base-ai.qcow2"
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
  # Leave no freed blocks in the image (#61): the guest's fstrim reaches the qcow2, which is then compressed.
  disk_discard       = "unmap"
  disk_detect_zeroes = "unmap"
  disk_compression   = true

  cd_content = {
    "user-data" = templatefile("${path.root}/cloud-init/user-data.tftpl", {
      ssh_public_key = trimspace(var.ssh_public_key)
      dev_admin      = var.dev_admin
    })
    # The same instance-id as the OS layer: cloud-init already made the users there and must not redo it.
    "meta-data" = "instance-id: goober-ai-orchestrator\n"
  }
  cd_label  = "cidata"
  boot_wait = "0s"

  ssh_username         = "aiuser"
  ssh_private_key_file = var.ssh_private_key_file
  ssh_timeout          = var.boot_timeout
  # finalize-image.sh removes aiuser's sudo, checks the result and powers off. If any check fails it exits without
  # powering off, Packer times out waiting for shutdown, and no image is saved.
  shutdown_command = "sudo /usr/local/sbin/goober-finalize-image"
  shutdown_timeout = var.boot_timeout
}

build {
  sources = ["source.qemu.ai_base"]

  # Versions and checksums of everything the script below downloads (#353).
  provisioner "file" {
    source      = "${path.root}/../scripts/pins"
    destination = "/tmp"
  }

  # The egress proxy runs from the image, root-owned, not from the writable 9p mount (#36).
  provisioner "file" {
    source      = "${path.root}/../orchestrator/egress.py"
    destination = "/tmp/egress.py"
  }

  # Mounts the data disk that keeps the swarm's state across rebuilds (#171), installed by provision.sh.
  provisioner "file" {
    source      = "${path.root}/../scripts/goober-persist.sh"
    destination = "/tmp/goober-persist.sh"
  }

  # The firewall (#347), installed by provision.sh.
  provisioner "file" {
    source      = "${path.root}/../scripts/goober-firewall.sh"
    destination = "/tmp/goober-firewall.sh"
  }

  # @WEB's private SearXNG (#97), installed by provision.sh.
  provisioner "file" {
    source      = "${path.root}/../scripts/install-searxng.sh"
    destination = "/tmp/install-searxng.sh"
  }

  # The task runner and what it imports, root-owned in the image too (#33).
  provisioner "shell" {
    inline = ["mkdir -p /tmp/goober-task"]
  }

  provisioner "file" {
    sources     = [
      "${path.root}/../orchestrator/task_runner.py",
      "${path.root}/../orchestrator/task_transfer.py",
      "${path.root}/../orchestrator/sandbox_inner.py",
      "${path.root}/../orchestrator/repo_snapshot.py",
      "${path.root}/../orchestrator/seccomp_policy.py",
      "${path.root}/../orchestrator/sandbox_cgroup.py",
    ]
    destination = "/tmp/goober-task/"
  }

  provisioner "file" {
    source      = "${path.root}/../scripts/finalize-image.sh"
    destination = "/tmp/goober-finalize-image"
  }

  provisioner "shell" {
    script = "../scripts/provision.sh"
  }
}
