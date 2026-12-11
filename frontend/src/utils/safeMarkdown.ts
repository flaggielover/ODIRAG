import DOMPurify from 'dompurify'
import { marked } from 'marked'

import { isAllowedMarkdownLink } from '@/utils/safeUrl'

// Allow-list of the structural tags `marked` emits. Anything that can load a
// resource on render (img, svg, video, picture, link, meta, base, iframe, ...)
// or carry script is dropped, so rendering never causes a network request.
const ALLOWED_TAGS = [
  'a', 'blockquote', 'br', 'code', 'del', 'em', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr',
  'li', 'ol', 'p', 'pre', 'strong', 'table', 'tbody', 'td', 'th', 'thead', 'tr', 'ul',
]
const ALLOWED_ATTR = ['href', 'title', 'align', 'start']

const purifier = DOMPurify()
let activeAllowList: ReadonlySet<string> | undefined

purifier.addHook('afterSanitizeAttributes', (node) => {
  if (node.nodeName !== 'A') return
  const href = node.getAttribute('href')
  if (href === null) return
  if (!isAllowedMarkdownLink(href, activeAllowList)) {
    node.removeAttribute('href')
    node.setAttribute('data-blocked-link', 'true')
    return
  }
  node.setAttribute('rel', 'noopener noreferrer nofollow')
})

/**
 * Render untrusted Markdown to HTML that cannot execute script or trigger any
 * network request on render. Links stay clickable only when they pass the
 * shared URL policy and, if `allowedLinks` is given, are one of those URLs.
 */
export function renderSafeMarkdown(content: string, allowedLinks?: readonly string[]): string {
  activeAllowList = allowedLinks === undefined ? undefined : new Set(allowedLinks)
  try {
    return purifier.sanitize(marked.parse(content, { async: false }), {
      ALLOWED_TAGS,
      ALLOWED_ATTR,
      ALLOW_DATA_ATTR: false,
      ALLOW_ARIA_ATTR: false,
      ADD_ATTR: ['data-blocked-link', 'rel'],
    })
  } finally {
    activeAllowList = undefined
  }
}
