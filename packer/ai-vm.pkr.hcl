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
  accelerator      = "kvm"
  memory           = 6144
  cpus             = 4
  headless         = true
  # The host's CPU, as vm.sh up uses: with QEMU's default model some CLIs (agy, opencode, kilo) fail to install or run.
  qemuargs         = [["-cpu", "host"]]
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
  ssh_timeout          = "5m"
  # finalize-image.sh removes aiuser's sudo, checks the result and powers off. If any check fails it exits without
  # powering off, Packer times out waiting for shutdown, and no image is saved.
  shutdown_command = "sudo /usr/local/sbin/goober-finalize-image"
  shutdown_timeout = "5m"
}

build {
  sources = ["source.qemu.ai_base"]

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
