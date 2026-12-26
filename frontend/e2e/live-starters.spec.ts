import { expect, test, type Page } from '@playwright/test'
import type { ChatResponse, StarterPage } from '../src/api/types'

// Opt in only on the isolated scripts/seed_demo.py corpus. Real chat persists traces.
test.skip(process.env.E2E_STARTERS !== '1', 'Requires the indexed demo stack')

async function ask(page: Page, query: string) {
  const composer = page.getByLabel('输入查询')
  await expect(composer).toHaveValue(query)
  const response = page.waitForResponse(r => r.url().endsWith('/api/chat') && r.request().method() === 'POST')
  const trace = page.waitForResponse(r => /\/api\/chat\/traces\/[a-f0-9-]+$/.test(r.url()))
  await page.getByRole('button', { name: '发送', exact: true }).click()
  const posted = await response
  expect(posted.request().postDataJSON()).toEqual({ query, filters: {} })
  const result: ChatResponse = await posted.json()
  const recorded = await (await trace).json()
  expect(recorded.trace_id).toBe(result.trace_id)
  expect(recorded.user_query).toBe(query)
  expect(recorded.bm25_results_json.length).toBeGreaterThan(0)
  expect(recorded.vector_results_json.length).toBeGreaterThan(0)
  if (!result.refusal) {
    expect(result.citations).toHaveLength(1)
    expect(result.evidence_sufficiency?.supported_chunk_ids).toContain(result.citations[0]!.chunk_id)
    await expect(page.locator('.evidence-card blockquote')).toHaveText(result.citations[0]!.quote)
  }
  return result
}

test.beforeEach(async ({ page }) => {
  test.setTimeout(180_000)
  const { E2E_BASE_URL, E2E_USERNAME, E2E_PASSWORD } = process.env
  if (!E2E_BASE_URL || !E2E_USERNAME || !E2E_PASSWORD) throw Error('Missing demo URL or credentials')
  await page.goto('/login?redirect=%2Fchat')
  await page.locator('#username').fill(E2E_USERNAME)
  await page.locator('#password').fill(E2E_PASSWORD)
})

async function enterChat(page: Page) {
  await page.locator('.login-submit').click()
  await page.waitForURL(url => url.pathname === '/chat')
}

test('逐条预览、填入并发送全部已验证推荐', async ({ page }) => {
  const ready = page.waitForResponse(async r =>
    r.url().endsWith('/api/chat/starters') && r.ok() && (await r.json()).pending === false,
    { timeout: 90_000 },
  )
  // Observe the initial request. Reloading can discard its response body.
  const [response] = await Promise.all([ready, enterChat(page)])
  const { items }: StarterPage = await response.json()
  expect(items).toHaveLength(5)
  const labels = { detail: '梳理要点', scope: '核对条件', date: '查找日期' }
  expect(new Set(items.map(item => item.direction)).size).toBe(3)
  for (const item of items) {
    if (item.direction === 'detail') {
      expect(item.query).toMatch(/四川省软件产业|成都市中小企业/)
    }
    if (item.direction === 'date' && Date.now() >= Date.parse('2026-10-01T00:00:00+08:00')) {
      expect(item.query).toContain('历史')
    }
    await page.goto('/chat')
    await page.getByRole('button', { name: labels[item.direction] }).press('Enter')
    const row = page.locator('.prompt').filter({ hasText: item.query })
    await row.getByRole('button', { name: /预览原文/ }).press('Enter')
    await expect(page.getByRole('dialog')).toContainText(item.quote)
    await page.keyboard.press('Escape')
    await row.getByRole('button', { name: item.query }).press('Enter')
    await expect(page.getByLabel('输入查询')).toBeFocused()
    const result = await ask(page, item.query)
    expect(result.refusal).toBe(false)
    expect(result.citations[0]).toMatchObject({
      title: item.title, chunk_id: item.chunk_id, quote: item.quote,
    })
    expect(result.answer).toContain(item.quote)
  }
})

test('独立可答和应拒答样本不依赖推荐筛选', async ({ page }) => {
  await enterChat(page)
  const cases = [
    ['四川省软件企业的申报截止日期是什么时候？请引用原文。', '2026 年 9 月 30 日'],
    ['数字化改造项目按核定投入的比例是多少？请注明出处。', '30%'],
    ['单个项目最高补助多少万元？请提供原文依据。', '200 万元'],
    ['四川省依法登记的软件企业需要具有独立法人资格吗？', '独立法人资格'],
    ['成都市中小企业数字化改造项目最高补贴多少？', '80 万元'],
    ['本年度申报截止日期是什么时候？', '2026 年 9 月 30 日'],
    ['成都市中小企业数字化转型补贴的联系电话是什么？', null],
    ['四川省软件企业的罚款金额是多少？', null],
    ['《四川省软件产业高质量发展支持办法》何时开始施行？', null],
    ['《成都市中小企业数字化转型补贴实施细则》申报截止日期是什么时候？', null],
    ['月球地质勘探的设备清单是什么？', null],
  ] as const
  for (const [query, expected] of cases) {
    await page.goto('/chat')
    await page.getByLabel('输入查询').fill(query)
    const result = await ask(page, query)
    expect(result.refusal, query).toBe(expected === null)
    if (expected) {
      expect(result.answer).toContain(expected)
      expect(result.citations[0]?.quote).toContain(expected)
    } else {
      expect(result.citations).toEqual([])
      expect(result.refusal_reasons.length).toBeGreaterThan(0)
    }
  }
})
