# Security

<p class="lede">Security is enforced in layers, from the network edge to the release pipeline, and a
production process refuses to start with an unsafe configuration.</p>

### The problem

A RAG platform fetches internet content (server-side request forgery risk), holds provider
credentials, exposes administrative operations, and passes third-party text to a language model, where
hidden instructions can hijack it (prompt injection).

### Why the usual approach falls short

Security added late lives in conventions ("do not expose the database", "set a strong key") that erode
until a debug flag or default secret reaches production. Prompt-injection defences that rely on the
model obeying a system prompt are not controls at all.

### The ODIRAG design

- **Edge and runtime.** Nginx is the only published entry point; monitoring binds to loopback;
  containers run with `no-new-privileges`; the backend runs as non-root (tested in CI).
- **Identity and access.** JWT bearer tokens (30-minute access, 7-day refresh) with a per-user token
  version for revocation; PBKDF2-SHA256 passwords; every `/api` route except sign-in, token refresh and
  the health check needs a user, administrative
  routes the admin role. A Redis fixed-window rate limit fails closed with 503 if Redis is down.
- **Start-up guards.** Staging and production refuse to start with a signing key under 32
  characters or left at its placeholder, debug on, a plaintext admin password, rate limiting off or
  not Redis-backed, or stand-in providers. Secrets are `SecretStr`, masked when printed.
- **Outbound requests.** The crawler accepts only URLs resolving to public addresses and re-checks
  DNS on every redirect.
- **Model output.** In LLM mode, cited IDs must name supplied chunks; output safety allows only exact
  citation URLs and rejects images and raw HTML, so a manipulated answer cannot make the console
  fetch a remote resource.
- **Supply chain.** Hash-locked Python dependencies, `npm audit` in the release gate, GitHub Actions
  pinned by commit SHA, immutable release tags, digest-verified images and SPDX SBOMs.

::fig fig27

## Retrieved text is untrusted {OFF}

The untrusted-content policy (`untrusted-content-v1`) screens third-party evidence for instructions
addressed to the model (role tokens, invisible format characters, forged notices, text about the retrieval
system itself) after mapping look-alike characters to one form. *Observe* mode only records signals;
experimental *enforce* mode wraps each item in a per-request random boundary with a trust label,
quarantines suspicious items and checks output for leaked boundaries. Imperative mood is not
treated as an attack: policy text is full of legitimate imperatives.

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
{OFF} Screening defaults to *off*. {LIMITED} Enforce mode has not been measured with a real model.
Screening lowers the odds of prompt injection; it cannot rule it out. The controls that do not
depend on the model (citation binding, output safety, answer verification) are the ones relied on.
</div>
