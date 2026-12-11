/**
 * Unified URL policy for every link the console renders from data it did not
 * author (model answers, crawled documents, source metadata).
 *
 * Mirrors backend `app/rag/output_safety.py::is_safe_external_url`:
 * only absolute http(s) URLs without credentials, whitespace or control
 * characters are linkable. Relative and protocol-relative URLs are rejected
 * because they resolve against the console origin or an attacker host.
 */

const SAFE_PROTOCOLS = new Set(['http:', 'https:'])
// C0/C1 control characters, whitespace, soft hyphen, and bidi/zero-width
// formatting characters (code point ranges, inclusive).
const UNSAFE_RANGES: ReadonlyArray<readonly [number, number]> = [
  [0x0000, 0x0020],
  [0x007f, 0x009f],
  [0x00ad, 0x00ad],
  [0x200b, 0x200f],
  [0x2028, 0x202e],
  [0x2060, 0x2064],
  [0xfeff, 0xfeff],
]

function hasUnsafeChar(value: string): boolean {
  if (value.includes('\\')) return true
  for (const char of value) {
    const code = char.codePointAt(0) ?? 0
    if (UNSAFE_RANGES.some(([low, high]) => code >= low && code <= high)) return true
  }
  return false
}

export function safeExternalUrl(raw: string | null | undefined): string | null {
  if (typeof raw !== 'string' || raw.length === 0) return null
  if (hasUnsafeChar(raw)) return null
  // `new URL` without a base rejects relative and protocol-relative input.
  if (!/^https?:\/\//i.test(raw)) return null
  let parsed: URL
  try {
    parsed = new URL(raw)
  } catch {
    return null
  }
  if (!SAFE_PROTOCOLS.has(parsed.protocol)) return null
  if (!parsed.hostname || parsed.username || parsed.password) return null
  return parsed.href
}

/** Value for a template `:href`; `undefined` drops the attribute entirely. */
export function safeHref(raw: string | null | undefined): string | undefined {
  return safeExternalUrl(raw) ?? undefined
}

/**
 * Whether an anchor target may stay clickable inside rendered Markdown.
 * When `allowList` is given (model answers), only those exact URLs are kept.
 */
export function isAllowedMarkdownLink(raw: string, allowList?: ReadonlySet<string>): boolean {
  if (/^#[\w\-.:]*$/.test(raw)) return true
  const safe = safeExternalUrl(raw)
  if (safe === null) return false
  if (allowList === undefined) return true
  return allowList.has(raw) || allowList.has(safe)
}
