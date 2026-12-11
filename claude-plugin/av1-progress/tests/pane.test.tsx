import { expect, test } from 'claude-code/testing'

const PANE = {
  plugin: 'av1-progress',
  component: 'Pane',
  requestId: 'av1-progress',
  props: {
    title: 'AV1 변환',
    isFocused: true,
    bodyColumns: 50,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 20 },
    view: {},
  },
} as const

const STATUS = {
  running: true,
  stop_pending: false,
  updated: '12:00:00',
  current: { idx: 6, total: 872, rel: 'VR/sample/movie.mp4', size_gb: 10, phase: '인코딩', pct: 48.2, speed: '3.21x', file_left_s: 754, file_end: '12:13' },
  totals: { done: 2, vr_kept: 1, skip_ratio: 0, fail: 0, video_saved_gb: 18, src_gb: 35, out_gb: 17, kept_files: 1, kept_gb: 20, kept_same_gb: 20, kept_same_files: 1, kept_other_files: 0, archived_files: 0, archived_gb: 0, missing_files: 0, unknown_files: 0, unknown_gb: 0 },
  free_gb: 390,
  backup_same_drive: true,
  backup_free_gb: null,
  eta: { remaining_s: 213840, files: 708, end: '11/15 09:30' },
  last_done: { rel: 'VR/prev/done.mp4', src_gb: 10.66, out_gb: 5.25 },
  run_start: '11-11 15:31',
  recent: [],
}

test('file name is hidden until the toggle is pressed', { options: { root: '/mnt/d/Videos' } }, async ($, on) => {
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: JSON.stringify(STATUS), stderr: '' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'av1', args: '' })

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /6/ }))?.text).toContain('872')
  expect((await ui.find({ type: 'Text', text: /48\.2%/ }))?.text).toContain('48.2% · 3.21x')
  expect((await ui.find({ type: 'Text', text: /현재 파일/ }))?.text).toBe('현재 파일 13분 남음 · 12:13 완료 예정')
  expect(await ui.find({ type: 'Text', text: /movie\.mp4/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /^완료/ }))?.text).toBe('완료 2개 · 영상 35.0 → 17.0 GB (−18.0 GB, 49%)')
  expect((await ui.find({ type: 'Text', text: /^원본 보관/ }))?.text).toBe('원본 보관 1개 20.0 GB (같은 드라이브)')
  expect((await ui.find({ type: 'Text', text: /^여유/ }))?.text).toBe('여유 390 GB (지금)')
  expect(await ui.find({ type: 'Text', text: /^확보/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /전체 남은/ }))?.text).toBe('전체 남은 시간 59시간 24분 · 11/15 09:30 종료 예정 · 708개')
  expect((await ui.find({ type: 'Text', text: /직전 파일/ }))?.text).toBe('직전 파일 10.7 → 5.3 GB (−5.4 GB, 49%)')
  expect(await ui.find({ type: 'Text', text: /done\.mp4/ })).toBeUndefined()

  await ui.press({ key: 'name' })
  expect((await ui.find({ type: 'Text', text: /movie\.mp4/ }))?.text).toContain('VR/sample/movie.mp4')

  await ui.press({ key: 'name' })
  expect(await ui.find({ type: 'Text', text: /movie\.mp4/ })).toBeUndefined()
  await ui.unmount()
})

test('/av1 name toggles the file name from the prompt', { options: { root: '/mnt/d/Videos' } }, async ($, on) => {
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: JSON.stringify(STATUS), stderr: '' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'av1', args: '' })

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /movie\.mp4/ })).toBeUndefined()
  const shown = await $.command.run({ command: 'av1', args: 'name' })
  expect(shown.text).toBe('파일명을 표시합니다.')
  expect((await ui.find({ type: 'Text', text: /movie\.mp4/ }))?.text).toContain('VR/sample/movie.mp4')
  const hidden = await $.command.run({ command: 'av1', args: 'name' })
  expect(hidden.text).toBe('파일명을 숨겼습니다.')
  await ui.unmount()
})

test('/av1 stop and cancel run status.py on the configured folder', { options: { root: '/mnt/d/Videos' } }, async ($, on) => {
  const runs: string[][] = []
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', (_, e) => {
    runs.push([...e.argv])
    return { value: { exitCode: 0, stdout: JSON.stringify(STATUS), stderr: '' } }
  })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  expect((await $.command.run({ command: 'av1', args: 'stop' })).text).toBe('현재 파일까지만 처리하고 멈춥니다.')
  expect(runs.at(-1)?.slice(-2)).toEqual(['/mnt/d/Videos', '--stop'])
  expect(runs.at(-1)?.[0]).toBe('python3')
  expect((await $.command.run({ command: 'av1', args: 'cancel' })).text).toBe('멈춤 예약을 취소했습니다.')
  expect(runs.at(-1)?.slice(-2)).toEqual(['/mnt/d/Videos', '--cancel'])
})

test('on Windows status.py runs with python', { options: { root: 'D:\\Videos' } }, async ($, on) => {
  const runs: string[][] = []
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'windows' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', (_, e) => {
    runs.push([...e.argv])
    return { value: { exitCode: 0, stdout: JSON.stringify(STATUS), stderr: '' } }
  })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  await $.command.run({ command: 'av1', args: 'stop' })
  expect(runs.at(-1)?.[0]).toBe('python')
  expect(runs.at(-1)?.slice(-2)).toEqual(['D:\\Videos', '--stop'])
})

test('with no folder set, the pane stays closed and /av1 says how to set it', async ($, on) => {
  const opened: string[] = []
  const runs: string[][] = []
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', (_, e) => {
    opened.push(e.id)
    return { value: { isPlaced: true } }
  })
  on('process.run', (_, e) => {
    runs.push([...e.argv])
    return { value: { exitCode: 0, stdout: JSON.stringify(STATUS), stderr: '' } }
  })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  expect((await $.command.run({ command: 'av1', args: '' })).text).toContain('/config')
  expect(opened).toEqual([])
  expect(runs).toEqual([])
})

test('a run started in Windows is labelled, not shown as stopped', { options: { root: '/mnt/d/Videos' } }, async ($, on) => {
  const status = { ...STATUS, where: 'Windows' }
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: JSON.stringify(status), stderr: '' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'av1', args: '' })

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /Windows 실행/ }))?.text).toContain('Windows 실행')
  expect(await ui.find({ type: 'Text', text: /멈춤\)/ })).toBeUndefined()
  await ui.unmount()
})

test('a session that never types /av1 opens nothing and runs nothing', { options: { root: '/mnt/d/Videos' } }, async ($, on) => {
  const opened: string[] = []
  const runs: string[][] = []
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', (_, e) => {
    opened.push(e.id)
    return { value: { isPlaced: true } }
  })
  on('process.run', (_, e) => {
    runs.push([...e.argv])
    return { value: { exitCode: 0, stdout: JSON.stringify(STATUS), stderr: '' } }
  })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  expect(opened).toEqual([])
  expect(runs).toEqual([])
  await $.command.run({ command: 'av1', args: '' })
  expect(opened).toEqual(['av1-progress'])
  expect(runs.length).toBe(1)
})

test('originals on another drive show that drive and its free space', { options: { root: 'D:\Videos' } }, async ($, on) => {
  const status = { ...STATUS, totals: { ...STATUS.totals, kept_same_gb: 0, kept_same_files: 0, kept_other_files: 1 }, backup_same_drive: false, backup_free_gb: 812.4 }
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'windows' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: JSON.stringify(status), stderr: '' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'av1', args: '' })

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^원본 보관/ }))?.text).toBe('원본 보관 1개 20.0 GB (다른 드라이브)')
  expect((await ui.find({ type: 'Text', text: /^여유/ }))?.text).toBe('여유 390 GB (지금) · 백업 드라이브 812 GB')
  await ui.unmount()
})

test('with no original kept the pane says so, apart from the video reduction', { options: { root: '/mnt/d/Videos' } }, async ($, on) => {
  const status = { ...STATUS, totals: { ...STATUS.totals, kept_files: 0, kept_gb: 0 }, backup_same_drive: null }
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: JSON.stringify(status), stderr: '' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'av1', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /원본/ }))?.text).toBe('보관 중인 원본 없음')
  expect((await ui.find({ type: 'Text', text: /^완료/ }))?.text).toContain('−18.0 GB')
  await ui.unmount()
})

test('archived, unknown and mixed-drive originals are each shown as checked', { options: { root: '/mnt/d/Videos' } }, async ($, on) => {
  const totals = { ...STATUS.totals, kept_files: 2, kept_gb: 30, kept_same_gb: 10, kept_same_files: 1, kept_other_files: 0, archived_files: 1, archived_gb: 20, unknown_files: 3, unknown_gb: 9 }
  const status = { ...STATUS, totals }
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: JSON.stringify(status), stderr: '' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'av1', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^원본 보관/ }))?.text).toBe(
    '원본 보관 2개 30.0 GB (같은 드라이브 1개 10.0 GB, 드라이브 확인 불가 1개) · 아카이브 1개 20.0 GB · 위치 확인 불가 3개',
  )
  await ui.unmount()
})

test('only archived originals are not shown as none kept', { options: { root: '/mnt/d/Videos' } }, async ($, on) => {
  const totals = { ...STATUS.totals, kept_files: 0, kept_gb: 0, kept_same_gb: 0, archived_files: 1, archived_gb: 20 }
  const status = { ...STATUS, totals }
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: JSON.stringify(status), stderr: '' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'av1', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /아카이브/ }))?.text).toBe('아카이브 1개 20.0 GB')
  expect(await ui.find({ type: 'Text', text: /원본 없음/ })).toBeUndefined()
  await ui.unmount()
})

test('a total time left with no rate for the encoder is shown as unknown', { options: { root: '/mnt/d/Videos' } }, async ($, on) => {
  const status = { ...STATUS, eta: { unknown: true, files: 12 } }
  on('command.register', () => ({ value: { command: 'av1' } }))
  on('session.info', () => ({ value: { platform: 'linux' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: JSON.stringify(status), stderr: '' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'av1', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /전체 남은/ }))?.text).toBe('전체 남은 시간 알 수 없음 (이 인코더 설정의 속도 기록 없음) · 12개')
  await ui.unmount()
})
