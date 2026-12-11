import { describe, expect, it } from 'vitest'

import { isAllowedMarkdownLink, safeExternalUrl, safeHref } from '@/utils/safeUrl'

const ch = (code: number): string => String.fromCharCode(code)

describe('safeExternalUrl', () => {
  it.each([
    ['https://www.sc.gov.cn/policy/1.html', 'https://www.sc.gov.cn/policy/1.html'],
    ['http://example.gov', 'http://example.gov/'],
    ['HTTPS://EXAMPLE.GOV/x', 'https://example.gov/x'],
  ])('accepts absolute http(s) URL %s', (raw, expected) => {
    expect(safeExternalUrl(raw)).toBe(expected)
  })

  it.each([
    '//attacker.example/p.png',
    '/policy/1.html',
    'policy/1.html',
    'javascript:alert(1)',
    'JaVaScRiPt:alert(1)',
    'data:image/png;base64,AAAA',
    'vbscript:msgbox',
    'file:///etc/passwd',
    'https://user:pw@example.gov/x',
    'https://example.gov@attacker.example/x',
    ' https://example.gov',
    `java${ch(9)}script:alert(1)`,
    `https://exa${ch(10)}mple.gov`,
    `https://example.gov/${ch(0x202e)}x`,
    `https://example.gov/${ch(0x200b)}x`,
    'https:\\\\attacker.example',
    'https://',
    '',
    null,
    undefined,
  ])('rejects %j', (raw) => {
    expect(safeExternalUrl(raw)).toBeNull()
    expect(safeHref(raw)).toBeUndefined()
  })
})

describe('isAllowedMarkdownLink', () => {
  const allow = new Set(['https://www.sc.gov.cn/policy/1.html'])

  it('keeps fragments and allow-listed links', () => {
    expect(isAllowedMarkdownLink('#article-3', allow)).toBe(true)
    expect(isAllowedMarkdownLink('https://www.sc.gov.cn/policy/1.html', allow)).toBe(true)
  })

  it('rejects unlisted links when an allow-list is given', () => {
    expect(isAllowedMarkdownLink('https://www.sc.gov.cn/policy/2.html', allow)).toBe(false)
    expect(isAllowedMarkdownLink('https://www.sc.gov.cn.attacker.example/policy/1.html', allow)).toBe(false)
  })

  it('accepts any safe absolute link without an allow-list', () => {
    expect(isAllowedMarkdownLink('https://other.gov.cn/x')).toBe(true)
    expect(isAllowedMarkdownLink('//other.gov.cn/x')).toBe(false)
  })
})
