// Entirely fictional. Shared by the guided walkthrough and the policy lab.
export const policies = [
  { version: 1, start: '2023-01-01', end: '2024-01-01', reason: '已到期', rate: 5, cap: 10 },
  { version: 2, start: '2024-01-01', end: '2025-01-01', reason: '已废止', rate: 10, cap: 20 },
  { version: 3, start: '2025-01-01', end: '2026-01-01', reason: '已到期', rate: 15, cap: 30 },
  { version: 4, start: '', end: '', reason: '不确定', rate: 20, cap: 35 },
].map((p) => ({
  ...p,
  content: [
    '青屿市研发补助办法' + (p.start ? '' : '（征求意见稿）'),
    '第一条　本办法旨在支持持续开展研发活动的企业。',
    '第二条　申请主体为青屿市依法登记的小微企业。',
    '第三条　申请人应如实填报年度项目情况。',
    '第四条　研发支出须提供相应凭证，单独列账。',
    '第五条　受理机构负责材料核验及项目公示。',
    '第六条　按核定研发支出的 ' + p.rate + '% 给予补助。',
    '第七条　每家企业每年获得的补助不得超过 ' + p.cap + ' 万元。',
    '第八条　同一项目不得重复申请。',
    '第九条　核定结果将通过受理窗口告知申请人。',
    '第十条　' + (p.start ? '本办法自 ' + p.start + ' 起施行。' : '施行日期待定。'),
  ].join('\n'),
}))

export function example(edition: number) {
  const policy = policies[edition]!
  const year = policy.start.slice(0, 4)
  return {
    ...policy,
    year,
    question: '青屿市的研发补助，' + year + ' 年 6 月能申请多少？',
    evidence: [
      {
        claim: '符合条件的小微企业可申请研发支出的 ' + policy.rate + '%',
        section: '第六条',
        quote: '按核定研发支出的 ' + policy.rate + '% 给予补助。',
      },
      {
        claim: '每家企业每年最高 ' + policy.cap + ' 万元',
        section: '第七条',
        quote: '每家企业每年获得的补助不得超过 ' + policy.cap + ' 万元。',
      },
    ],
  }
}
