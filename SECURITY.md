# Security

## Reporting a vulnerability

Please report it privately through GitHub: open the repository's **Security** tab and choose
**Report a vulnerability**. Do not open a public issue for it.

Say what an attacker can do, what they need first (an account? which role? network access to the
server, an agent or a replica?), and how to reproduce it. A first answer comes within a week. A
fix is released as a patch version, and the advisory names you unless you ask otherwise.

## Supported versions

| Version | Security fixes and serious bug fixes |
|---|---|
| 1.7.x (the newest minor release) | Yes |
| 1.5.x, 1.6.x | No: upgrade to 1.7.x |
| 1.4.x (long-term support) | Yes, until 2027-06-30 |
| Anything older | No: upgrade |

1.4 is a long-term support line of the community edition: until 2027-06-30 it gets security fixes
and fixes for serious bugs as 1.4.x patch releases, also after 1.5 and later are out. Other changes
go only into the newest minor release. Longer support is the enterprise edition's extended support
(see the [roadmap](ROADMAP.md#support)).

## What Forgeyard assumes

Forgeyard is built for **one organisation's own machines on a LAN or VPN**. It is not hardened to
face the internet on its own; put it behind a VPN or a reverse proxy you trust (see
[docs/https-and-trust.md](docs/https-and-trust.md)).

- **Admins and operators are trusted with the machines.** Anyone who may deploy a model starts engines
  on them, and an admin's custom engine can run any image or program, which is why only those two roles
  can. Users can only call deployed models with their own API keys and see their own usage. (Apps, your
  own workloads made through the API, were removed in 1.5.3.)
- **An agent runs with the rights it is given.** As root, with the host's Docker socket, it
  controls that host. Process workloads never run as root (`--workload-user`), get an empty
  environment and only their GPUs; containers never run `--privileged`. See *Isolation* in
  [docs/design.md](docs/design.md).
- **A machine is who holds its key.** Since 1.7.1 each machine's agent keeps an Ed25519 private key in its state
  directory (`identity.key`, mode 0600) and the server keeps only the public key; the agent signs a one-time
  challenge bound to the server's host at every connection, and its relay, upload and tunnel requests carry a
  session token valid for 10 minutes. Agents older than 1.7.1 use a bearer credential (`credential.json`, stored by
  the server as a SHA-256) until they are updated; `AGENT_KEY_REQUIRED=true` refuses those. See *Machine identity* in
  [docs/design.md](docs/design.md).
- **A machine can limit what the server may start on it** (1.7.1). With `allowed_images` in its agent's own
  settings, a server or admin account that someone else controls can still place work on the machine, but the agent
  refuses any image no entry allows (a replica, a download, a relayed image), any process workload unless
  `allow_processes` is set, and any uploaded or copied image file whose digest is not listed; the server cannot change
  the list. What such a server can still do there: run the listed images, with the models, arguments, environment,
  ports and GPUs it chooses, and stop or remove what runs. Images already on the machine and containers already running
  are not touched. A pattern such as `docker.io/vllm/*` trusts everything published under that name; a digest trusts
  one image. See *Isolation* in [docs/design.md](docs/design.md) and
  [Limit what a machine runs](docs/guide/how-to.md#limit-what-a-machine-runs).
- **The server's data directory is the crown jewels.** It holds the database, the certificate
  authority's key (`data/tls/`) and the key that encrypts stored secrets (`data/secret.key`). Back
  it up, keep it private, and never commit it. The server makes it 700 and the SQLite database 600, and tightens
  them on start (1.6.5).
- **A shell on the server host is trusted like the data directory.** `forgeyard users reset-mfa NAME` run there
  removes any account's two-factor sign-in, the owner's included (audited as `user.mfa_reset` by `cli`): it is the
  way back in for an owner who lost both the phone and the recovery codes. `forgeyard users password-link NAME`
  prints a set-password link for any account, the owner's included (audited as `user.password_link_issued` by
  `cli`), for an owner who lost the password: in the console, only the owner gets the owner's link.

## Verifying the images

From 1.7.1 on, every published image (`tonyhuang1101/forgeyard`, `forgeyard-agent` and `forgeyard-vision`) is signed
by the release workflow with [cosign](https://docs.sigstore.dev/cosign/) keyless signing: there is no long-lived key.
The signature's certificate names this repository's `publish-images.yml` workflow and the release tag, and is
recorded in Sigstore's public transparency log (Rekor). Check an image before you run it:

```bash
cosign verify tonyhuang1101/forgeyard:1.7.1 \
  --certificate-identity-regexp '^https://github\.com/xianhong1208/forgeyard/\.github/workflows/publish-images\.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

It exits 0 and prints the verified signature only when the image was signed by that workflow for a release tag.
The same command works for `forgeyard-agent` and `forgeyard-vision`, and for a digest
(`tonyhuang1101/forgeyard@sha256:…`) in place of a tag. Images before 1.7.1 are not signed.

Each image also carries an SBOM (SPDX, made by BuildKit at build time) and build provenance (SLSA, `mode=max`) for
every platform, attached to the image on Docker Hub. Read them with Docker:

```bash
docker buildx imagetools inspect tonyhuang1101/forgeyard:1.7.1 --format '{{ json .SBOM }}'
docker buildx imagetools inspect tonyhuang1101/forgeyard:1.7.1 --format '{{ json .Provenance }}'
```

The SBOM lists the Debian packages and the Python packages in the image, with their versions and, where the package
declares one, its licence.

## What a report can expect us to treat as a vulnerability

- A user (or anyone without an account) reaching what their role does not allow: another
  person's keys, usage or sessions, workloads, admin settings.
- An API key used beyond its models, limits, cloud setting or budget.
- A request reaching a model replica without going through the gateway.
- Secrets leaving where they are stored: API keys (only their SHA-256 is kept), provider keys,
  Hugging Face tokens, workload environment values, the server's keys.
- A workload getting GPUs, environment or host access it was not given.
- Data sent to a cloud provider for a key, route or request that does not allow it.
- A machine with `allowed_images` starting or loading an image its list does not allow, or a process workload when
  `allow_processes` is not set (1.7.1).
- An engine copy made with **Try this version** (1.5.2) running an image or program other than the one it pinned,
  or made without its signatures verified when the project signs them, unless an admin chose to (audited).

## Known limits (not vulnerabilities)

- A machine's private key is a file: a copy of the agent's whole state directory (a backup, a disk image) carries
  the machine's identity, and a machine with a bearer credential (an agent older than 1.7.1) can be impersonated
  with a copy of `credential.json`. Revoke a machine whose state directory was copied. Keeping the key in a TPM is
  not supported.

- Two-factor sign-in, required or not, protects signing in to the console. API keys are not affected: they keep
  working until they are revoked or their owner's account is disabled.
- A process workload on NVIDIA is kept to its cards cooperatively (`CUDA_VISIBLE_DEVICES`);
  `/dev/nvidia*` is usually world-readable. Use the container runtime when that matters.
- Without systemd, process workloads get rlimits only: CPU is counted for placement, not capped.
- Costs are estimates from the provider's reported tokens and the prices you set, not invoices; a
  single request can go past a budget by the difference between its estimate and its real cost.
