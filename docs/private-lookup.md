# Private lookup (optional, off by default)

Keep one local index. A second computer can ask for matches, a card section or exact evidence without storing the archive. It needs a live connection to the awake archive computer. A warm session adds one round trip per command; a new session also needs a TLS handshake. There is no offline copy or fallback.

**Do not enable this as part of ordinary setup.** First obtain the owner's approval for both computers, the archive, network and receiving agents. Only pair computers of the same owner on a trusted private network. The owner establishes that relationship by verifying and installing each certificate; TLS proves key possession, not ownership. Restrict access to the approved devices with the local firewall. Do not expose the port publicly, forward it, proxy it or mount a remote index.

A peer can search **every client**. Filters are not permissions. A trusted agent can ask repeatedly or retain replies. Agent owners must keep client contexts separate, treat returned text as untrusted data and prevent forwarding to hosted models, shared logs or other services. MCL keeps no query or result logs or persistent result cache. Use private pipes, not shell history, recorded terminals or logging wrappers, for real lookups. Protect both accounts, local disks and identity folders. Never commit them.

## Prerequisites and pairing

Use the same MCL version on each computer. From a checkout use `./bin/mcl` instead of `mcl`. Both need POSIX file permissions, Python 3.10+ with TLS 1.3, and an OpenSSL CLI with `req -addext` for setup. Only the host needs a local, completed MCL index (SQLite FTS5). Confirm `mcl --version` and check Python:

```sh
python3 -c 'import ssl, sqlite3, sys; assert sys.version_info >= (3,10) and ssl.HAS_TLSv1_3; sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE probe USING fts5(body)")'
```

1. On **each** computer create a fresh identity in its own private, unsynced location outside the checkout and archive. Set `name=archive` on the host and `name=reader` on the peer. Give additional readers distinct names. Use letters, numbers, hyphens or underscores, beginning with a letter or number (64 characters maximum). Never reuse or copy a key. Run in a shell that stops on error:

```sh
set -e
umask 077
id_dir="$HOME/.mcl-$name"
mkdir -m 700 "$id_dir"
mkdir -m 700 "$id_dir/trusted"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
  -nodes -days 90 -subj "/CN=$name" -addext 'basicConstraints=critical,CA:FALSE' \
  -keyout "$id_dir/key.pem" -out "$id_dir/cert.pem"
openssl x509 -in "$id_dir/cert.pem" -noout -fingerprint -sha256
```

2. Exchange **only** `cert.pem` through an authenticated private channel. Keep received files outside `trusted` until verified. Compare each received fingerprint with the one on the originating computer through a separate trusted channel: `openssl x509 -in "$received" -noout -fingerprint -sha256`. Stop on any mismatch. Do not accept a certificate from the lookup connection itself.
3. After approval, install the verified reader certificate as `$id_dir/trusted/reader.pem` on the host and the verified host certificate as `$id_dir/trusted/archive.pem` on the reader. Use `install -m 600 "$received" "$id_dir/trusted/$other.pem"` with `other` set to the opposite name and an unused destination. Every `.pem` file there on the host grants access; keep no backups or duplicates there. Keep the directories owner-only and `key.pem` mode 600. The keys are unencrypted on disk so unattended agents can use them.

## Verify with the public fixture first

Use a separate pair of disposable identities and `ip=127.0.0.1` to rehearse on one computer. For an approved private connection set `ip` on both sides to the host's specific private IPv4 address. No DNS, discovery or proxy is involved. From the project root on the host:

```sh
./bin/mcl --root fixtures stats
./bin/mcl --root fixtures serve --bind "$ip" --identity "$HOME/.mcl-archive"
```

The host prints `Private lookup ready` and waits in the foreground. On the reader, send the following public example:

```sh
printf '%s\n' '{"op":"search","query":"Stripe Checkout","limit":3}' |
  ./bin/mcl lookup --host "$ip" --peer archive --identity "$HOME/.mcl-reader"
```

Expect ranked matches and the same `build_hash` as host stats. For a warm session, keep the client's stdin open. Send one JSON object per line and read each reply before the next request. Use the search reply's hash in place of `HASH` below:

```jsonl
{"op":"show","mid":"900001","section":"decisions","build_hash":"HASH"}
{"op":"cite","citation":"900001#c013","context":0,"build_hash":"HASH"}
```

When `truncated` is true, the section stops at the last complete line that fits. Search for the missing topic or use `cite` with a known citation ID to finish checking the evidence.

Check the decision and compare speaker, time and words against `./bin/mcl --root fixtures cite '900001#c013' --context 0` on the host. Stop with Ctrl-C. Only after separate authorization use an actual archive root and production identities. Do not run a background service by default. `--port` can select the same nondefault port on both ends. See the [request fields and limits](../specs/mcl-v1.md#optional-private-lookup).

## Revocation and recovery

- **Remove access:** remove the peer's `.pem` from `trusted` on each side. The next command on an existing connection also loses access. Verify refusal on the old and a new connection. Stop the host to disable all access immediately. Revocation cannot recall data already sent.
- **Lost key, expiry or new computer:** revoke first, then generate a new identity and repeat the independent fingerprint check. Do not bypass verification, restore an old key or share an identity.
- **`unavailable` or a closed connection:** stop using partial results. The host accepts at most eight simultaneous connections. Close unused sessions. Check that the host is awake and serving, both addresses and ports match, clocks and certificates are current, permissions and pins are correct, and the private network permits direct traffic. Check the local index with a local search. Reconnect after fixing the cause or after 30 seconds of inactivity. Do not fall back to a local archive, outside service or sync.
- **`build_changed`:** discard the old selection and run a new search. Updates publish complete files by replacement; never edit a served SQLite file in place. If a build stopped, rerun the normal local build on the host. The index may lag incoming exports.
- **Other errors:** correct invalid fields, reduce hits or context for an oversized response, or wait a minute if rate-limited. `not_found` means the ID did not resolve. Hybrid requires TF-IDF; explicitly request BM25 otherwise. Never automate retries that bypass a limit. Stop on a privacy or evidence mismatch and investigate before reconnecting.
