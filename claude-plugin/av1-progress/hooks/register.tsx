import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Status } from '../types'

const PANE = 'av1-progress'
const TITLE = 'AV1 변환'
// Bump the tag when Status changes shape: it declines what an older version stored.
const status = atom({ plugin: 'av1-progress', key: 'status' } as const, null, { shape: 'status-8' })
// Session-only toggle: file names stay hidden until asked for.
const showName = atom({ plugin: 'av1-progress', key: 'showName' } as const, false)

const bar = (pct: number, width: number) => {
  const w = Math.max(10, width)
  const full = Math.round((pct / 100) * w)
  return '█'.repeat(full) + '░'.repeat(w - full)
}

// Shorten a long path to fit: keep the file name, trim from the front.
const fit = (text: string, width: number) => (text.length <= width ? text : '…' + text.slice(text.length - width + 1))

// 213840 -> "59시간 24분"
const hm = (secs: number) => {
  const m = Math.round(secs / 60)
  if (m < 1) return '1분 미만'
  return m >= 60 ? `${Math.floor(m / 60)}시간 ${m % 60}분` : `${m}분`
}

// "144.7 → 69.1 GB (−75.6 GB, 48%)"
const shrink = (src: number, out: number) =>
  `${src.toFixed(1)} → ${out.toFixed(1)} GB (−${(src - out).toFixed(1)} GB, ${src > 0 ? Math.round((out / src) * 100) : 0}%)`

// where the originals are, as checked now: kept originals on the folder's drive still take its space
const originalsLine = (t: Status['totals']) => {
  const parts: string[] = []
  if (t.kept_files > 0) {
    // a drive that could not be identified is said so, never taken for another drive
    const unknown = t.kept_files - t.kept_same_files - t.kept_other_files
    const where =
      t.kept_same_files === t.kept_files
        ? ' (같은 드라이브)'
        : t.kept_other_files === t.kept_files
          ? ' (다른 드라이브)'
          : ` (${[
              t.kept_same_files ? `같은 드라이브 ${t.kept_same_files}개 ${t.kept_same_gb.toFixed(1)} GB` : '',
              t.kept_other_files ? `다른 드라이브 ${t.kept_other_files}개` : '',
              unknown ? `드라이브 확인 불가 ${unknown}개` : '',
            ]
              .filter(Boolean)
              .join(', ')})`
    parts.push(`원본 보관 ${t.kept_files}개 ${t.kept_gb.toFixed(1)} GB${where}`)
  }
  if (t.archived_files > 0) parts.push(`아카이브 ${t.archived_files}개 ${t.archived_gb.toFixed(1)} GB`)
  if (t.unknown_files > 0) parts.push(`위치 확인 불가 ${t.unknown_files}개`)
  if (t.missing_files > 0) parts.push(`기록된 위치에 없음 ${t.missing_files}개`)
  return parts.length ? parts.join(' · ') : '보관 중인 원본 없음'
}

const WHERE: Record<string, string> = { Windows: '  (Windows 실행)', other: '  (다른 환경에서 실행 중)' }

// the folder av1batch converts, as this Claude Code sees it (D:\Videos, /mnt/d/Videos)
let root = ''
// status.py runs with python on Windows (python3 there is the Microsoft Store stub), python3 elsewhere
let python = 'python3'
// polling starts with the first /av1, so sessions that never ask for the pane do no work
let isPolling = false

export const register: Register = (on, options) => {
  root = String(options.root ?? '').trim()

  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'av1',
      description: '실험 기능: AV1 변환 패널 (/av1 name: 파일명 보기/숨기기, stop: 현재 파일 후 멈춤, cancel: 멈춤 취소)',
    })
    if (root && (await $.session.info()).platform === 'windows') python = 'python'
    return next(e)
  })

  on('command.run', { command: 'av1' }, async ($, e) => {
    if (!root) return { text: '변환 폴더가 설정되지 않았습니다. /config 에서 av1-progress 의 Video folder 를 정하세요.' }
    if (!isPolling) {
      isPolling = true
      await poll($)
      $.clock.every(5000, () => void poll($))
    }
    await $.ui.open({ id: PANE, title: TITLE })
    const arg = e.args.trim()
    if (arg === 'name') {
      const isShown = await update($, showName, v => !v)
      return { text: isShown ? '파일명을 표시합니다.' : '파일명을 숨겼습니다.' }
    }
    if (arg === 'stop' || arg === 'cancel') {
      await poll($, arg === 'stop' ? '--stop' : '--cancel')
      return { text: arg === 'stop' ? '현재 파일까지만 처리하고 멈춥니다.' : '멈춤 예약을 취소했습니다.' }
    }
    return { text: 'AV1 변환 패널을 열었습니다.' }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    const s = await read($, status)
    const isNameShown = await read($, showName)
    const cols = Math.max(24, (e.props as { bodyColumns?: number }).bodyColumns ?? e.viewport?.columns ?? 60)

    if (!s) return <Text dimColor>불러오는 중…</Text>
    if (s.error) return <Text color="red">상태 읽기 실패: {s.error}</Text>

    const c = s.current
    const t = s.totals
    const last = s.last_done
    const toggle = () => void update($, showName, v => !v)
    const toggleStop = () => void poll($, s.stop_pending ? '--cancel' : '--stop')

    return (
      <Box flexDirection="column">
        <Text>
          파일 <Text bold>{c ? c.idx : '-'}</Text> / {c ? c.total : '-'}
          {s.running ? <Text dimColor>{WHERE[s.where ?? ''] ?? ''}</Text> : <Text color="yellow">  (멈춤)</Text>}
        </Text>
        {c && c.pct !== undefined ? (
          <Text>
            <Text color="cyan">{bar(c.pct, cols - 16)}</Text> {c.pct.toFixed(1)}%{c.speed ? ` · ${c.speed}` : ''}
          </Text>
        ) : (
          <Text dimColor>{c ? `${c.phase} 중` : s.running ? '다음 파일 준비 중' : '처리 중인 파일 없음'}</Text>
        )}
        {s.running && c && c.file_left_s !== undefined && (
          <Text>
            현재 파일 {hm(c.file_left_s)} 남음 · <Text bold>{c.file_end}</Text> 완료 예정
          </Text>
        )}
        {isNameShown && c && <Text dimColor>{fit(c.rel, cols)}</Text>}
        {t.done > 0 && (
          <Text>
            완료 {t.done}개 · 영상 {shrink(t.src_gb, t.out_gb)}
          </Text>
        )}
        {t.done > 0 && (
          <Text>
            {originalsLine(t)}
          </Text>
        )}
        <Text>
          여유 {Math.round(s.free_gb)} GB (지금)
          {s.backup_free_gb != null ? ` · 백업 드라이브 ${Math.round(s.backup_free_gb)} GB` : ''}
        </Text>
        {s.eta?.pending && <Text dimColor>전체 남은 시간 계산 중…</Text>}
        {s.eta?.unknown && <Text dimColor>전체 남은 시간 알 수 없음 (이 인코더 설정의 속도 기록 없음) · {s.eta.files}개</Text>}
        {s.eta && s.eta.remaining_s !== undefined && (
          <Text>
            전체 남은 시간 <Text bold>{hm(s.eta.remaining_s)}</Text> ·{' '}
            {s.running ? `${s.eta.end} 종료 예정` : '멈춤 상태'} · {s.eta.files}개
          </Text>
        )}
        {last && (
          <Text dimColor>
            직전 파일 {shrink(last.src_gb, last.out_gb)}
          </Text>
        )}
        {isNameShown && last && <Text dimColor>{fit(last.rel, cols)}</Text>}
        {s.stop_pending && s.running && <Text color="yellow">현재 파일 후 멈춤 예약됨</Text>}
        <Button key="name" plain hotkey="n" dimColor onPress={toggle}>
          {isNameShown ? '파일명 숨기기' : '파일명 보기'}
        </Button>
        {s.running && (
          <Button key="stop" plain hotkey="s" dimColor onPress={toggleStop}>
            {s.stop_pending ? '멈춤 취소' : '현재 파일 후 멈춤'}
          </Button>
        )}
      </Box>
    )
  })
}

// Runs status.py, with --stop or --cancel to reserve or cancel a stop, and stores its answer.
async function poll($: EngineInterface, action?: '--stop' | '--cancel') {
  let fresh: Status
  try {
    const argv = [python, `${$.plugin.root}/hooks/status.py`, root, ...(action ? [action] : [])]
    const r = await $.process.run(argv, { timeoutMs: 20000 })
    fresh = r.exitCode === 0 ? (JSON.parse(r.stdout) as Status) : { ...emptyStatus(), error: r.stderr.slice(-300) }
  } catch (err) {
    fresh = { ...emptyStatus(), error: String(err).slice(0, 300) }
  }
  await update($, status, () => fresh)
}

function emptyStatus(): Status {
  return {
    running: false,
    stop_pending: false,
    updated: '',
    current: null,
    totals: { done: 0, vr_kept: 0, skip_ratio: 0, fail: 0, video_saved_gb: 0, src_gb: 0, out_gb: 0, kept_files: 0, kept_gb: 0, kept_same_gb: 0, kept_same_files: 0, kept_other_files: 0,
      archived_files: 0, archived_gb: 0, missing_files: 0, unknown_files: 0, unknown_gb: 0 },
    free_gb: 0,
    run_start: null,
    recent: [],
  }
}
