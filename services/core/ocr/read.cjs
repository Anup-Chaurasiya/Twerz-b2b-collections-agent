const { createWorker } = require('tesseract.js')
const fs = require('node:fs')
const path = require('node:path')
async function read() {
  const input = fs.readFileSync(0)
  const langPath = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'twerz-lang-'))
  try {
    for (const code of ['eng','hin']) {
      const name = code + '.traineddata.gz'
      fs.copyFileSync(path.join(require('@tesseract.js-data/' + code).langPath, name), path.join(langPath, name))
    }
    const worker = await createWorker('eng+hin', 1, { cacheMethod: 'none', langPath })
    try {
      const result = await worker.recognize(input)
      if (result.data.text.length > 4000) throw Error('Page too long')
      process.stdout.write(result.data.text)
    } finally { await worker.terminate() }
  } finally {
    for (const code of ['eng','hin']) fs.rmSync(path.join(langPath, code + '.traineddata.gz'), { force: true })
    fs.rmdirSync(langPath)
  }
}
read().catch(() => process.exit(1))
