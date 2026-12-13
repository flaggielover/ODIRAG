import { expect, test } from '@playwright/test'
import { installApiFixtures, loginAsAdmin } from './fixtures'

test.use({ contextOptions: { reducedMotion: 'reduce' } })

test('公开演示不调用检索接口，工作台仍要求登录', async ({ page }) => {
  const calls: string[] = []
  page.on('request', (r) => {
    if (new URL(r.url()).pathname.startsWith('/api/')) calls.push(r.url())
  })
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Beyond answers.')
  await page.getByRole('button', { name: /核验证据/ }).click()
  await expect(page.locator('#pipeline .result')).toContainText('第七条')
  await page.locator('.trace-demo summary').click()
  await expect(page.getByText('停止条件')).toBeVisible()
  await page.getByRole('button', { name: '[2]', exact: true }).click()
  await expect(page.locator('mark.lit')).toContainText('30 万元')
  await page.getByRole('button', { name: '政策时间轴' }).click()
  await page.getByRole('button', { name: '2024' }).click()
  const slider = page.getByRole('slider')
  await expect(page.locator('.paper h3')).toHaveText('已废止')
  await slider.press('Home')
  await expect(page.locator('.paper h3')).toHaveText('尚未施行')
  await page.getByRole('button', { name: '2023' }).click()
  await expect(page.locator('.paper h3')).toHaveText('施行中')
  await slider.press('End')
  await expect(page.locator('.paper h3')).toHaveText('已到期')
  await page.getByRole('button', { name: '草案' }).click()
  await expect(page.locator('.paper h3')).toHaveText('不确定')
  await page.getByRole('button', { name: '质量保障' }).click()
  await page.getByRole('button', { name: /溯源/ }).click()
  await expect(page.locator('#architecture .result')).toContainText('Lineage')
  expect(calls).toEqual([])
  await installApiFixtures(page)
  await page.getByRole('link', { name: '开始问答', exact: true }).click()
  await expect(page).toHaveURL(/login\?redirect=.*chat/)
})

test('关系筛选、图谱局部展开和版本联动', async ({ page }) => {
  await page.goto('/overview#explore')
  await page.getByRole('button', { name: '知识图谱' }).click()
  await page.getByRole('button', { name: '展开条款与企业关联' }).click()
  await page.getByLabel('关系筛选').selectOption('条款')
  await expect(page.getByRole('button', { name: '创新局' })).toBeHidden()
  await page.getByRole('button', { name: '研发支出' }).click()
  await expect(page.getByText(/项目须提供/)).toBeVisible()
  await page.getByRole('button', { name: '放大' }).click()
  await expect(page.locator('.plot')).toHaveCSS('height', '412.5px')
  await page.getByRole('button', { name: '版本对照' }).click()
  await page.getByLabel('右侧版本').selectOption('2')
  await expect(page.locator('.diff').filter({ hasText: '15%' })).toBeVisible()
  await page
    .locator('.compare article')
    .first()
    .evaluate((el) => (el.scrollTop = 190))
  await expect
    .poll(() =>
      page
        .locator('.compare article')
        .last()
        .evaluate((el) => el.scrollTop),
    )
    .toBeGreaterThan(100)
})

test('快捷操作保留焦点，支持键盘选择、搜索和退出', async ({ page }) => {
  await installApiFixtures(page)
  await loginAsAdmin(page)
  await page.keyboard.press('Control+k')
  const input = page.getByRole('combobox')
  await expect(input).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await expect(input).toHaveAttribute('aria-activedescendant', 'command-1')
  await input.fill('搜索知识库')
  await input.press('Enter')
  await expect(page.locator('#document-query')).toBeFocused()
  await page.keyboard.press('Meta+k')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toBeHidden()
  await page.goto('/history')
  await page.locator('summary').first().click()
  await expect(page.locator('.markdown-content')).toBeVisible()
  await page.goto('/settings')
  await expect(page.getByText('deterministic-test-model')).toBeVisible()
})

test('移动端排版与减弱动效下的图形基线', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/overview')
  await expect(page.getByRole('button', { name: '播放动画' })).toBeVisible()
  const art = page.locator('.hero canvas')
  await expect(art).toBeVisible()
  // Baseline scoped to self-drawn art, independent of the platform CJK fonts.
  if (process.platform === 'linux')
    await expect(art).toHaveScreenshot('field.png', { maxDiffPixelRatio: 0.01 })
  const initial = await art.screenshot()
  await page.getByRole('button', { name: '下一幅' }).click()
  await expect(page.getByText(/证据链/)).toBeVisible()
  expect(await art.screenshot()).not.toEqual(initial)
  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
    const heading = await page.locator('h1').boundingBox()
    const graphic = await art.boundingBox()
    expect(
      heading &&
        graphic &&
        (graphic.y >= heading.y + heading.height - 1 || graphic.x >= heading.x + heading.width - 1),
    ).toBeTruthy()
  }
})

test('真实问答组件可定位引用，切换到检索列表', async ({ page }) => {
  await installApiFixtures(page)
  await loginAsAdmin(page, '/chat')
  await page.getByLabel('输入查询').fill('有哪些研发措施？')
  await page.getByLabel('输入查询').press('Control+Enter')
  await page.getByRole('button', { name: '定位引用 1' }).click()
  await expect(page.locator('.evidence-card.highlight')).toBeFocused()
  await page.getByRole('button', { name: '检索', exact: true }).click()
  await expect(page.locator('.retrieval-steps li')).toHaveCount(5)
})

test('文档加载失败可重试，弹窗可用 Escape 关闭', async ({ page }) => {
  await installApiFixtures(page)
  await page.route('**/api/documents?*', (route) => route.abort(), { times: 1 })
  await loginAsAdmin(page, '/documents')
  await page.getByRole('button', { name: '重试' }).click()
  await expect(page.locator('.documents-table')).toBeVisible()
  await page.goto('/sources')
  await page.getByRole('button', { name: '新增来源' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toBeHidden()
})

test('窄屏菜单与任务操作可用键盘访问', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 })
  await installApiFixtures(page)
  await loginAsAdmin(page, '/crawl-tasks')
  const button = page.getByRole('button', { name: '打开导航' })
  await button.click()
  await expect(page.locator('.sidebar-close')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(button).toBeFocused()
  await expect(page.getByRole('button', { name: '重试' })).toBeVisible()
  expect(await page.locator('.table-scroll').evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
})

test('滚动展示时文字始终保持完整对比度', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.setViewportSize({ width: 320, height: 690 })
  await page.goto('/overview')
  await expect(page.locator('.architecture > div').first()).toHaveCSS('opacity', '1')
  await expect(page.locator('.figures')).toHaveCSS('opacity', '1')
})
