const fs = require('fs'),
  { execFileSync: run } = require('child_process'),
  { chromium } = require('playwright')
const root = process.cwd(),
  rows = require(root + '/docs/content/videos/launch.json')
const out = root + '/output/makerhao-creator',
  mark =
    'data:image/svg+xml;base64,' +
    fs.readFileSync('frontend/public/brand/makerhao.svg').toString('base64')
fs.mkdirSync(out + '/brand', { recursive: true })
process.chdir(out)
fs.copyFileSync(root + '/frontend/public/brand/makerhao.svg', 'brand/mark.svg')
const topics = []
;(async () => {
  const b = await chromium.launch()
  const p = await b.newPage()
  async function shot(name, w, h, content) {
    await p.setViewportSize({ width: w, height: h })
    await p.setContent(
      `<style>*{box-sizing:border-box}body{margin:0;background:#f3f6ff;color:#101f44;font:600 36px "PingFang SC",sans-serif;overflow:hidden}main{padding:76px;background:radial-gradient(circle at 95% 0%,#b4eede,transparent 38%),linear-gradient(#e4ebfb 1px,transparent 1px),linear-gradient(90deg,#e4ebfb 1px,transparent 1px);background-size:auto,54px 54px,54px 54px;height:100vh}header{display:flex;align-items:center;gap:22px;letter-spacing:-1px;font-weight:800}img{width:84px}small{margin-left:auto;font-size:28px;letter-spacing:2px}h1{font-size:108px;line-height:1.24;letter-spacing:-5px;margin:48px 0 88px}em{color:#173edf;font-style:normal}article{background:#102044;border-radius:44px;padding:52px;color:white;box-shadow:0 26px 56px #10204424}section{margin:28px 0 12px;padding:28px;background:#20365f;border-radius:22px;font-size:46px}footer{position:absolute;bottom:100px;left:76px;right:76px;font-size:42px;line-height:1.65;font-weight:500}aside{display:flex;gap:12px;margin:105px 0 44px}i{height:9px;flex:1;border-radius:10px}</style>${content}`,
    )
    await p.screenshot({ path: name + '.png' })
  }
  await shot(
    'brand/avatar',
    1024,
    1024,
    `<img style="width:100%" src="${mark}">`,
  )
  await shot(
    'brand/banner',
    1920,
    640,
    `<main style="padding:120px 160px"><header style="font-size:64px"><img src="${mark}">MakerHao <small>罗浩　/　独立开发者</small></header><h1 style="margin:65px 0 26px;font-size:94px">用 AI 和代码，<em>把想法变成产品。</em></h1>AI Agent　 /　开源实践　 /　后端工程</main>`,
  )
  for (const [idx, [title, slug, topic, cover, scenes]] of rows.entries()) {
    const id = '0' + (idx + 1)
    let files = []
    for (const [j, [heading, a, c, voice]] of scenes.entries()) {
      const f = id + '-' + j
      await shot(
        f,
        1080,
        1920,
        `<main><header><img src="${mark}">MakerHao <small>开发记录　/　${id}</small></header><aside>${scenes.map((_, k) => '<i style="background:' + (k <= j ? '#173edf' : '#c8d3ed') + '"></i>').join('')}</aside><em>${topic}　 ·　0${j + 1} / 06</em><h1>${heading.split('|')[0]}<br><em>${heading.split('|')[1]}</em></h1><article><header style="color:#68edcf;font-size:30px">●　过程示意<small>makerhao.cn</small></header><section>${a}</section><section style="color:#76f4d6">${c}</section></article><footer>${voice}</footer></main>`,
      )

      if (!j) fs.copyFileSync(f + '.png', 'brand/' + id + '-cover.png')
      run('say', ['-v', 'Tingting', '-r', '204', '-o', f + '.aiff', voice])
      let d =
        +run('ffprobe', [
          '-v',
          'error',
          '-show_entries',
          'format=duration',
          '-of',
          'csv=p=0',
          f + '.aiff',
        ]) + 0.38
      run('ffmpeg', [
        '-v',
        'error',
        '-y',
        '-loop',
        '1',
        '-framerate',
        '24',
        '-i',
        f + '.png',
        '-i',
        f + '.aiff',
        '-t',
        String(d),
        '-vf',
        'fade=in:d=0.16,format=yuv420p',
        '-c:v',
        'libx264',
        '-threads',
        '3',
        '-preset',
        'ultrafast',
        '-crf',
        '19',
        '-af',
        'apad',
        '-c:a',
        'aac',
        '-ar',
        '44100',
        f + '.mp4',
      ])
      files.push("file '" + f + ".mp4'")
    }
    fs.writeFileSync(id + '.txt', files.join('\n'))
    run('ffmpeg', [
      '-y',
      '-loglevel',
      'error',
      '-f',
      'concat',
      '-safe',
      '0',
      '-i',
      id + '.txt',
      '-c',
      'copy',
      '-movflags',
      '+faststart',
      'episode-' + id + '.mp4',
    ])
    console.log(id, 'done')
    const article =
      '# ' +
      title +
      '\n\n' +
      scenes
        .map(
          ([h, a, b, v], n) =>
            '## ' +
            h.replace('|', '') +
            '\n\n' +
            v +
            '\n\n' +
            ([1, 4].includes(n)
              ? '![' + a + '，' + b + '](' + id + '-' + n + '.png)\n\n'
              : ''),
        )
        .join('') +
      '[阅读完整工程案例](https://makerhao.cn/posts/' +
      slug +
      ')\n'
    fs.writeFileSync(id + '.md', article)
    const script = scenes
      .map(
        ([, a, b, v], n) => '镜头' + (n + 1) + '　' + a + ' → ' + b + '\n' + v,
      )
      .join('\n\n')
    topics.push({
      id: 'mh-' + id,
      title,
      platform: 'B站',
      notes: '主题：' + topic + '\n' + article,
      stage: '创作中',
      script,
      assets: 'episode-' + id + '.mp4 · brand/' + id + '-cover.png',
      date: '',
      link: '',
      review: '',
      suggestion: '',
    })
  }
  fs.writeFileSync('creator.json', JSON.stringify(topics, null, 2))
  await b.close()
})().catch((e) => {
  console.error(e)
  process.exit(1)
})
