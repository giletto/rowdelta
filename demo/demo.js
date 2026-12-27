import { connect } from './bridge.js'

const get = (id) => document.getElementById(id)
const editor = get('editor')
const status = get('status')
const example = { fills: get('fills').defaultValue, settlements: get('settlements').defaultValue }
let inputs = example
let result
let failed = false

const compare = connect((message) => {
  failed = true
  status.textContent = message
  status.className = 'failure'
  get('reload').hidden = false
  editor.close()
})

function busy(value) {
  for (const name of ['correct', 'edit', 'export', 'reset', 'apply'])
    get(name).disabled = failed || value
  for (const control of get('inputs').elements) control.disabled = failed || value
  get('report').setAttribute('aria-busy', String(value))
}

async function run(next, note) {
  get('error').textContent = ''
  busy(true)
  try {
    const report = await compare(next)
    result = report
    inputs = next
    // The shared HTML renderer escapes each text field and validates dates and amounts.
    get('report').innerHTML = report.body
    const original = inputs.fills === example.fills && inputs.settlements === example.settlements
    get('correct').hidden = !original
    get('reset').hidden = original
    status.className = ''
    status.textContent =
      (original ? 'Synthetic book · Check LDN-07, order EX-1042.' : note) +
      ' ' +
      report.matched +
      ' matched · ' +
      report.breaks +
      (report.breaks === 1 ? ' break.' : ' breaks.')
    editor.close()
  } catch (error) {
    if (failed) return
    if (editor.open) get('error').textContent = error.message
    else {
      status.className = 'failure'
      status.textContent = error.message
    }
  } finally {
    busy(false)
    get('export').disabled = !result
  }
}

get('correct').onclick = async () => {
  const settlements = example.settlements.replace('210.85,0.30,-211.15', '210.85,0.25,-211.10')
  await run(
    { fills: example.fills, settlements },
    'LDN-07 / EX-1042 · Fee €0.30 → €0.25. Net cash −€211.10.',
  )
  if (!get('reset').hidden) get('reset').focus({ preventScroll: true })
}
get('reset').onclick = async () => {
  await run(example)
  if (!get('correct').hidden) get('correct').focus({ preventScroll: true })
}

get('edit').onclick = () => {
  get('error').textContent = ''
  get('fills').value = inputs.fills
  get('settlements').value = inputs.settlements
  editor.showModal()
}
get('inputs').onreset = () => {
  get('error').textContent = ''
}
get('inputs').onsubmit = (event) => {
  event.preventDefault()
  run({ fills: get('fills').value, settlements: get('settlements').value }, 'Edited ledgers.')
}

for (const file of document.querySelectorAll('input[type=file]')) {
  file.onchange = async () => {
    const selected = file.files[0]
    if (!selected) return
    try {
      if (selected.size > 128 * 1024)
        throw new Error('File exceeds 128 KiB. Use the CLI for larger files.')
      const text = new TextDecoder('utf-8', { fatal: true }).decode(await selected.arrayBuffer())
      get(file.dataset.for).value = text
      get('error').textContent = ''
    } catch (error) {
      get('error').textContent = error instanceof TypeError ? 'Choose a UTF-8 CSV file.' : error.message
    }
    file.value = ''
  }
}

get('export').onclick = () => get('downloads').showModal()
for (const button of document.querySelectorAll('.close'))
  button.onclick = () => button.closest('dialog').close()

for (const button of document.querySelectorAll('[data-format]')) {
  button.onclick = () => {
    const format = button.dataset.format
    const type = { html: 'text/html', json: 'application/json', jsonl: 'application/x-ndjson' }[format]
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([result[format]], { type }))
    link.download = (format === 'jsonl' ? 'breaks.' : 'settlement.') + format
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    get('downloads').close()
  }
}
run(example)
