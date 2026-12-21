# linux-scripts

A collection of standalone Linux and AWS administration scripts.

---

## Developer tools

### `claude-resume-wrapper.sh` — Claude Code usage-limit retry wrapper

Starts a fresh, explicitly identified Claude Code session by default. When
Claude displays its rate-limit menu with the safe "Stop and wait" option
selected, the wrapper confirms it and sends `continue` after each retry interval
until the session can proceed. If Claude exits on a limit instead, the wrapper
relaunches that exact session rather than whichever session happens to be
newest. Interactive Claude options pass through on the initial launch, and
`--continue` or `--resume` can be used when you intentionally want an existing
session. The wrapper preserves Claude's interactive terminal UI and stops on
unrelated errors. By default it retries every 15 minutes, up to 24 times.

**Dependencies:** Claude Code, Bash, `expect`, and `uuidgen`

```bash
chmod +x claude-resume-wrapper.sh
sudo install -m 0755 claude-resume-wrapper.sh /usr/local/bin/claude-smart

# Start a fresh session.
claude-smart

# Start fresh with normal Claude options.
claude-smart --name billing-fix --model opus
claude-smart --worktree billing-fix --model sonnet

# Deliberately continue or resume an existing session.
claude-smart --continue
claude-smart --resume SESSION_ID

# Optional: retry every 30 minutes with no retry limit.
CLAUDE_SMART_RETRY_SECONDS=1800 CLAUDE_SMART_MAX_RETRIES=0 claude-smart
```

Non-interactive (`--print`), background, cloud, remote-control, non-persistent,
and forked sessions are rejected because their lifecycle conflicts with this
interactive auto-resume wrapper.

### `gmail-draft` — Gmail drafts and sends with clean links (macOS, Windows)

Creates, updates, lists, deletes and sends Gmail drafts through the standard
Gmail API, and downloads attachments. It exists because the claude.ai Gmail
connector rewrites every link into a `google.com/url?q=` redirect. This script
sends a raw RFC 2822 message instead, then reads the stored draft back and
refuses to send if any link was rewritten. Your Gmail signature is appended
automatically, since Gmail only adds it in its own compose window. `delete`,
`update` and `send-draft` work on drafts only and refuse anything not labelled
`DRAFT`. `send-draft` sends a draft that already exists, wherever it was made,
and refuses one containing `google.com/url?q=` redirects unless
`--allow-redirects` is passed.

**Dependencies:** Python 3 standard library only, and a Google Cloud OAuth
client of type *Desktop app* with the Gmail API enabled. Credentials live in
the macOS login Keychain, or on Windows in Credential Manager (generic
credentials named `gmail-draft:client_id`, `gmail-draft:client_secret` and
`gmail-draft:refresh_token`).

```bash
ln -s "$PWD/gmail-draft" ~/.local/bin/gmail-draft

# First run: sign in and store the client + refresh token in Keychain.
gmail-draft auth --client-json ~/Desktop/client_secret_XXX.json
# Later runs (e.g. after a scope change) reuse the stored client.
gmail-draft auth

gmail-draft create --to a@example.com --subject "Hi" --body-file body.txt
gmail-draft create --cc a@example.com --subject "Hi" --body-file body.txt   # no --to: add it in Gmail
gmail-draft create --reply-to MESSAGE_ID --reply-all --body-file body.txt --attach report.docx
gmail-draft create --to a@example.com --subject "Chart" --body-file body.txt \
  --html-file body.html --inline chart.png               # body.html has <img src="cid:chart.png">
gmail-draft update DRAFT_ID --body-file revised.txt     # keeps recipients and thread
gmail-draft list --query "to:a@example.com"
gmail-draft delete DRAFT_ID
gmail-draft send --to a@example.com --subject "Hi" --body-file body.txt
gmail-draft send-draft DRAFT_ID                          # send a saved draft as-is
gmail-draft fetch MESSAGE_ID --thread --out ~/Desktop/inbox-files

# Inbox triage: one line per thread, a thread as plain text, archiving.
gmail-draft inbox --days 14                  # threads with mail in the last 14 days
gmail-draft inbox --days 14 --apply-rules    # also archive threads an archive rule matches
gmail-draft inbox --query older_than:14d --matched-only --limit 2000   # bulk cleanup preview
gmail-draft read THREAD_ID                   # quoted history in replies trimmed; --quotes keeps it
gmail-draft archive THREAD_ID [...]          # removes the Inbox label; --undo puts it back
```

`inbox` flags each thread: `U` unread, `M` you wrote in it, `L` the last
message is yours, `D` it has a draft, `S` starred. Archive rules live in
`~/.config/gmail-draft/archive-rules.jsonl`, one JSON object per line, for
example `{"from": "noreply@github\\.com", "note": "GitHub notifications"}`.
`from` and `subject` are case-insensitive regular expressions matched against
the latest message; when both are given, both must match. A rule never matches
a thread you wrote in, have a draft in, or starred. `archive` needs the
`gmail.modify` permission: run `gmail-draft auth` once after updating.

#### Windows

1. Install Python 3 from [python.org](https://www.python.org/downloads/windows/)
   (the installer's default options include the `py` launcher).
2. Save the script, without a file extension, to a folder of its own:

   ```powershell
   mkdir $HOME\tools
   Invoke-WebRequest https://raw.githubusercontent.com/jgiambona/linux-scripts/master/gmail-draft -OutFile $HOME\tools\gmail-draft
   ```

3. Sign in once. A browser tab opens; choose your work Google account and
   allow access:

   ```powershell
   py $HOME\tools\gmail-draft auth --client-json $HOME\Downloads\client_secret_XXX.json
   ```

   Then delete the client JSON file; the credentials are stored in
   Credential Manager.

4. Use it the same way as on a Mac, with `py $HOME\tools\gmail-draft` in place
   of `gmail-draft`:

   ```powershell
   py $HOME\tools\gmail-draft create --to a@example.com --subject "Hi" --body-file body.txt
   ```

Body and HTML files are read as UTF-8. To update, repeat the
`Invoke-WebRequest` line. To remove the stored sign-in, delete the three
`gmail-draft:` entries in Control Panel → Credential Manager → Windows
Credentials, and remove the app at myaccount.google.com/permissions.

`--inline IMAGE` (repeatable, needs `--html-file`) shows an image inside the
HTML body rather than as an attachment: the HTML refers to it as
`<img src="cid:FILENAME">`, using the file's name exactly. Gmail drops images
embedded as `data:` URIs, so this is the way to put a chart in a message.
Images must be PNG, JPEG, GIF or WebP, judged by the file's contents, not its
extension (mail clients do not show SVG inline).
The script refuses an image the HTML never shows, an empty or mislabelled
image, and a file name needing URL encoding (letters, digits, `.`, `_` and `-`
only). It warns, without refusing, about a `cid:` with no image behind it,
since quoted mail can carry those. It also checks that the stored draft still
shows each image inline. The plain-text part carries no images, and `update`
replaces inline images as it does attachments, so pass `--inline` again.

A draft can be named by its id (`r-123...`) or by the message id at the end
of a Gmail `#drafts?compose=` URL. `fetch` skips inline images such as
signature logos unless `--include-inline` is passed, and never overwrites a
file. Scopes: `gmail.compose`, `gmail.readonly`, `gmail.settings.basic`.

---

## Scripts

### AWS

#### `route53-export.sh` — Route 53 DNS export (recommended)

Exports all DNS records from an AWS Route 53 hosted zone. Supports multiple output formats and accepts an AWS CLI profile, making it suitable for multi-account environments. This is the preferred script for Route 53 exports.

**Dependencies:** `aws` CLI, `jq`

**Formats:** `bind` (default), `csv`, `json`, `powerdns`, `yaml`

By default the output is saved to a file named after the domain (e.g. `example.com.zone`, `example.com.csv`). Use `--no-save` to print to stdout instead.

```bash
# Export as BIND zone file (default), saving to example.com.zone
./route53-export.sh --profile myprofile --domain example.com

# Export as CSV, printing to stdout
./route53-export.sh --profile myprofile --domain example.com --format csv --no-save

# Export using a known zone ID
./route53-export.sh --profile myprofile --id Z1234567890ABC --format json

# Save to a specific file
./route53-export.sh --profile myprofile --domain example.com --output /tmp/example.zone
```

---

#### `route53-export-bind.sh` — Route 53 export, BIND/tab-separated (legacy)

An earlier, simpler version of the Route 53 exporter. Outputs records in a raw tab-separated format using `jq`. The AWS profile is hardcoded to `ndc`; use `route53-export.sh` instead if you need a different profile or a specific output format.

**Dependencies:** `aws` CLI, `jq`

```bash
./route53-export-bind.sh --domain example.com
./route53-export-bind.sh --id Z1234567890ABC
```

---

#### `route53-export-2.sh` — Route 53 export, positional argument (legacy)

An even earlier version. Takes the domain name as a positional argument and hardcodes `--profile ndc`. Output is tab-separated and includes some sed-based post-processing (strips the apex label, normalises TTLs, unescapes `\052` → `*`). Prefer `route53-export.sh` for new use.

**Dependencies:** `aws` CLI, `jq`

```bash
./route53-export-2.sh example.com
```

---

#### `s3_delete_all_buckets.sh` — Delete all S3 buckets under a profile

Lists every bucket in an account and deletes them, including all object versions and delete markers (required for versioning-enabled buckets). Deletes objects in batches of up to 1000 and retries automatically on API throttling.

**Warning:** This is destructive and irreversible. Edit the `PROFILE` variable at the top of the script before running.

**Dependencies:** `aws` CLI, `jq`

```bash
# Edit PROFILE="your-profile" in the script first, then:
./s3_delete_all_buckets.sh
```

---

### Linux maintenance

#### `check-reboot-reqd.sh`

Checks whether a Linux system needs to be rebooted by detecting two conditions:

1. Libraries that have been deleted on disk but are still mapped into running processes (indicates a package upgrade that requires a restart).
2. A mismatch between the running kernel (`uname -r`) and the kernel that would boot next (`/boot/vmlinuz`).

Exit code `0` means a reboot is required; `1` means none is needed (unusual convention — designed for use in monitoring scripts).

```bash
./check-reboot-reqd.sh
echo $?   # 0 = reboot required, 1 = no reboot needed
```

---

#### `clean-centos-disk-space.sh`

Frees disk space on CentOS systems by removing:

- Log files over 50 MB or older than 30 days (truncated, not deleted)
- yum caches and temporary files
- WP-CLI, Composer, npm, and node-gyp caches
- mock build caches
- User home directory caches
- Core dump files
- cPanel `error_log` files

Can be run directly from GitHub via curl:

```bash
curl -Ls https://raw.githubusercontent.com/jgiambona/linux-scripts/master/clean-centos-disk-space.sh | sudo bash
```

---

#### `clean-fedora-old-kernels.sh`

Removes all but the latest installed kernel on Fedora using `dnf`. Safe to run after a kernel upgrade to reclaim `/boot` space.

**Dependencies:** `dnf`

```bash
sudo ./clean-fedora-old-kernels.sh
```

---

### MySQL Workbench

#### `wb_admin_export.py` — Patched MySQL Workbench export module

A modified version of MySQL Workbench's internal `wb_admin_export.py` module that restores compatibility with older MySQL server versions. This is not a standalone script — it is a drop-in replacement for the file installed by MySQL Workbench.

To apply, replace the file at:

```
/usr/lib64/mysql-workbench/modules/wb_admin_export.py
```
