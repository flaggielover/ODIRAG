/* global document, Path2D */
// Run with node scripts/render-landscape.mjs after changing either illustration.
// Preprint the ink and grain once, keeping the animation thread responsive.
import { chromium } from 'playwright'
import { Buffer } from 'node:buffer'
import { URL } from 'node:url'
import { writeFile } from 'node:fs/promises'
const browser = await chromium.launch()
try {
  const page = await browser.newPage()
  for (const name of ['day', 'night']) {
    const url = await page.evaluate(printLandscape, name === 'night')
    await writeFile(
      new URL('../public/prints/' + name + '.webp', import.meta.url),
      Buffer.from(url.split(',')[1], 'base64'),
    )
  }
} finally {
  await browser.close()
}

function printLandscape(night) {
  const tau = 2 * Math.PI
  const { sin, cos } = Math
  const plate = document.createElement('canvas')
  plate.width = 1200
  plate.height = 900
  const c = plate.getContext('2d')
  c.scale(1.5, 1.5)
  let seed = 28761
  function random() {
    seed = (Math.imul(1664525, seed) + 1013904223) | 0
    return (seed >>> 0) / 4294967296
  }
  const ink = night ? '#101e29' : '#1f302d'
  const cream = '#fff3d4'
  const sky = night ? '#324e63' : '#edc79c'
  const sun = night ? '#ffedb8' : '#df5029'
  const water = night ? '#91abae' : '#f7e9c3'
  function dot(x, y, r, color) {
    c.fillStyle = color
    c.beginPath()
    c.arc(x, y, r, 0, tau)
    c.fill()
  }
  function path(d, color, width = 0) {
    const p = new Path2D(d)
    if (width) {
      c.strokeStyle = color
      c.lineWidth = width
      c.stroke(p)
    } else {
      c.fillStyle = color
      c.fill(p)
    }
  }
  function hill(d, color, hatch, lines, angle) {
    const clip = new Path2D(d + ' L820 630 H-20 Z')
    c.fillStyle = color
    c.fill(clip)
    c.save()
    c.clip(clip)
    c.strokeStyle = hatch
    c.beginPath()
    for (let i = 0; i < lines; i++) {
      const x = random() * 800,
        y = 160 + random() * 450,
        l = random() * 30
      c.moveTo(x, y)
      c.lineTo(x + l * cos(angle), y + l * sin(angle) + random() * 1.2)
    }
    c.lineWidth = 0.82
    c.stroke()
    c.restore()
  }

  c.fillStyle = sky
  c.fillRect(0, 0, 800, 600)
  // Layered, dry-brush cloud banks.
  function cloud(x, y, w, h) {
    c.fillStyle = night ? '#b2cfc82a' : '#fff7d6a3'
    c.beginPath()
    for (let i = 0; i < 230; i++) {
      const t = random()
      const dx = x + w * t
      const dy = y - random() * h * sin(t * 3.14) * (0.62 + 0.3 * sin(t * 13))
      c.moveTo(dx, dy)
      c.ellipse(dx, dy, random() * 32 + 6, random() * 5 + 0.5, -0.045, 0, tau)
    }
    c.fill()
  }
  cloud(-80, 115, 340, 68)
  cloud(635, 164, 325, 87)
  cloud(172, 252, 320, 47)
  if (night) {
    for (let i = 0; i < 220; i++) dot(random() * 800, random() * 320, random() * 1.3, cream)
  }
  const sx = night ? 308 : 538,
    sy = night ? 163 : 188
  dot(sx, sy, night ? 85 : 124, sun)
  if (night) dot(sx - 30, sy - 22, 80, sky)
  cloud(491, 253, 328, 34)
  cloud(-180, 189, 316, 28)
  // Successive ridges converge on the river mouth.
  hill(
    'M-20 219 L46 202 102 226 138 222 196 246 282 216 310 218 392 189 475 238 520 231 553 247 632 212 680 228 743 205 820 212',
    night ? '#697f87' : '#cf8661',
    '#fff5d52c',
    9500,
    -0.72,
  )
  hill(
    'M-20 172 Q45 187 116 240 T261 258 Q334 252 400 285 T551 266 L589 259 Q706 235 820 281',
    night ? '#4e696d' : '#ab5737',
    '#522f2833',
    10000,
    0.55,
  )
  hill(
    'M-20 246 Q66 209 164 257 T280 295 Q400 262 465 284 T610 279 L820 290',
    night ? '#638486' : '#a5a379',
    '#fce9b944',
    11000,
    -0.42,
  )
  path('M0 315 H800 V600 H0Z', water)
  for (let i = 0; i < 2700; i++) {
    const x = random() * 800,
      y = 315 + random() * 268
    c.fillStyle = i % 2 ? '#7b766744' : '#fffbe785'
    c.fillRect(x, y, random() * 38, random() * 1.1)
  }
  hill(
    'M-20 241 Q37 235 136 286 T281 321 L508 320 Q641 304 683 275 L820 242',
    night ? '#284552' : '#596f61',
    '#252f2c44',
    8600,
    0.53,
  )
  path(
    'M-10 318 C227 319 578 317 579 330 S316 344 245 364 Q90 403 460 414 Q750 425 810 462 L810 620 H-10Z',
    water,
  )
  hill(
    'M-20 273 Q80 269 241 329 Q260 334 470 332 Q414 344 207 359 Q30 379 274 407 Q418 438 166 509 L-20 545',
    night ? '#3c6564' : '#85916a',
    '#1e423350',
    15500,
    -0.47,
  )
  hill(
    'M-20 335 Q148 405 232 420 Q416 455 70 536 L-20 545',
    night ? '#203742' : '#3d5442',
    '#d5c78344',
    13200,
    0.44,
  )
  hill(
    'M-20 624 L820 613 L820 258 Q711 280 644 326 Q622 342 487 352 Q248 372 455 391 Q598 401 669 425 Q814 476 418 529 L202 612 L820 620',
    night ? '#1d3946' : '#485f4d',
    '#c3b98055',
    15200,
    -0.35,
  )
  hill('M-20 616 Q311 614 629 509 T820 311', night ? '#192e38' : '#a7462d', '#e9ae7066', 10300, -0.66)
  // Woodcut cypresses, made of tapering notches.
  function tree(x, y, h, color) {
    const w = h * (0.042 + random() * 0.037)
    c.save()
    c.translate(x, y)
    c.rotate(random() * 0.12 - 0.06)
    c.fillStyle = color
    c.fillRect(-w * 0.11, -h * 0.8, w * 0.22, h * 0.8)
    c.beginPath()
    for (const side of [1, -1]) {
      for (let i = 0; i <= 90; i++) {
        const t = (side === 1 ? i : 90 - i) / 90
        c.lineTo(
          w * side * Math.pow(sin(Math.PI * t), 0.64) * (0.5 + 0.74 * t) * (0.81 + random() * 0.26),
          -h + t * h * 0.88,
        )
      }
    }
    c.fill()
    c.restore()
  }
  for (let i = 0; i < 85; i++) {
    const x = random() * 145
    tree(660 + x, 333 - x * 0.28, 13 + random() * 29, ink)
  }
  for (const [x, y, h] of [
    [88, 376, 91],
    [109, 380, 60],
    [120, 389, 41],
    [630, 389, 87],
    [654, 384, 64],
    [675, 391, 133],
    [692, 377, 95],
    [714, 418, 58],
    [90, 510, 230],
    [60, 509, 162],
    [112, 525, 135],
    [744, 503, 241],
    [785, 520, 295],
  ])
    tree(x, y, h, ink)
  hill(
    'M-20 404 C75 497 218 458 341 497 L373 508 355 522 302 538 333 551 267 576 238 607 820 621',
    ink,
    '#c5ac7544',
    15200,
    -0.64,
  )
  hill('M-20 630 L291 614 Q511 536 625 541 Q755 538 820 415', ink, '#ccb97044', 12000, -0.83)
  for (let i = 0; i < 1400; i++) {
    const x = random() * 800,
      y = 510 + random() * 100
    if (x < 227 || x > 657) {
      const h = random() * 45,
        dir = x < 227 ? 1 : -1
      path(
        'M' + x + ' ' + y + 'q' + dir * h * 0.35 + ' ' + -h * 0.84 + ' ' + h * 0.6 * dir + ' ' + -h,
        i % 5 ? '#848351' : sun,
        1.2,
      )
      if (i % 5 === 0) dot(x + h * 0.6 * dir, y - h, 2 + random() * 2, night ? cream : '#ea7040')
    }
  }
  // The reader and an opened book.
  c.translate(289, 491)
  path('M-14 -49 L9 -48 L15 -3 23 2 7 2 0 -31 -7 -5 -2 1 -21 1 -16 -5Z', '#191c1a')
  path('M-4 -88 Q15 -97 13 -82 L17 -76 13 -74 13 -67 5 -67 5 -62 -8 -63Z', '#a64e2c')
  path('M-11 -66 Q-14 -72 -12 -80 C-25 -103 15 -107 15 -89 L7 -87 6 -80 Q1 -85 1 -77 L-4 -68Z', '#211f19')
  path('M-10 -68 L6 -67 13 -42 8 -34 -20 -39 -17 -55Z', '#d74722')
  path('M-12 -66 Q-35 -81 -52 -69 Q-70 -60 -88 -77 Q-65 -51 -44 -64 T-12 -60Z', '#c94623')
  path('M15 -63 L28 -60 43 -70 38 -56 26 -48 17 -49Z', ink)
  path('M14 -64 L28 -60 40 -70 37 -58 26 -51 17 -51Z', cream)
  path('M1 -62 L9 -50 26 -55 27 -49 6 -40 -3 -52', '#f4713d')
  dot(27, -53, 3.4, '#963921')
  // A single seeded grain pass keeps the texture stable while the camera moves.
  const pixels = c.getImageData(0, 0, plate.width, plate.height)
  const data = pixels.data
  for (let i = 0; i < data.length; i += 4) {
    const noise = (random() + random() - 1) * 42
    for (let k = i; k < i + 3; k++) data[k] = data[k] + noise
  }
  c.putImageData(pixels, 0, 0)
  return plate.toDataURL('image/webp', 0.75)
}
