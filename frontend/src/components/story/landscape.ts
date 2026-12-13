type Ink = CanvasRenderingContext2D
const tau = 2 * Math.PI
const { sin, cos } = Math

export function flock(c: Ink, time: number, breeze: number, night: boolean) {
  const paper = '#fffae6'
  // The pages drift off the book, then fold into silhouettes.
  for (let i = 0; i < 15; i++) {
    const t = (i / 15 + time / (tau / 0.33)) % 1
    const x = 321 + 394 * t + 84 * sin(6 * t) + 44 * sin(16 * t) * sin(t * 3.14) + breeze * 24 * sin(3.14 * t)
    const y = 434 - 469 * t + 37 * sin(8 * t) + 34 * sin(i * 7.73 + time * 1.65) * sin(t * 3.14)
    const span = (0.65 + sin(i * 17) * 0.25 + 0.36 * sin(t * 3.14)) * Math.min(1, t * 25)
    const wing = sin(i * 2.5 + time * 4.62)
    c.save()
    c.translate(x, y)
    c.scale(span, span)
    c.rotate(-0.54 + 0.46 * cos(i * 11 + time * 1.32))
    c.fillStyle = night || t < 0.46 ? paper : '#1b2625'
    c.beginPath()
    c.moveTo(0, 1)
    if (t < 0.46) {
      c.quadraticCurveTo(-6, 4, -18, -4 + wing * 5)
      c.lineTo(-9, -16 + wing * 6)
      c.quadraticCurveTo(-3, -13, 7, -12)
      c.lineTo(16, -17 - wing * 4)
      c.lineTo(14, -4)
      c.lineTo(0, 1)
      c.fill()
      c.strokeStyle = '#563720'
      c.lineWidth = 0.75
      c.stroke()
      c.beginPath()
      c.moveTo(7, -12)
      c.lineTo(0, 1)
      c.moveTo(2, -8)
      c.lineTo(-7, -11 + wing * 3)
      c.moveTo(1, -5)
      c.lineTo(-9, -9 + wing * 3)
      c.stroke()
    } else {
      c.quadraticCurveTo(-7, -6, -19, -7 + wing * 11)
      c.quadraticCurveTo(-6, -12 + wing * 9, 1, -3)
      c.quadraticCurveTo(8, -12 + wing * 9, 17, -8 + wing * 10)
      c.quadraticCurveTo(7, -6, 0, 1)
      c.fill()
    }
    c.restore()
  }
}
