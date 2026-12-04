export type Current = {
  idx: number
  total: number
  rel: string
  size_gb: number
  phase: string
  estimate?: string
  preset?: string
  pos_s?: number
  dur_s?: number
  pct?: number
  eta_s?: number
  // time left for this file including verify, and its expected finish "HH:MM"
  file_left_s?: number
  file_end?: string
  fps?: string
  speed?: string
  bitrate?: string
  phase_s?: number
}

export type Status = {
  running: boolean
  // where the run is: 'here' this machine and OS, 'Windows' a Windows run seen from WSL,
  // 'other' one this pane cannot see as a process (a WSL run seen from Windows) whose logs keep changing
  where?: 'here' | 'Windows' | 'other' | null
  stop_pending: boolean
  updated: string
  current: Current | null
  totals: {
    done: number
    vr_kept: number
    skip_ratio: number
    fail: number
    // net free space gained on the disk (originals still in the backup dir count against it)
    saved_gb: number
    src_gb: number
    out_gb: number
  }
  free_gb: number
  // time left for the whole run; pending until the first work list is built
  eta?: { pending?: boolean; remaining_s?: number; files?: number; end?: string } | null
  // the most recently finished conversion
  last_done?: { rel: string; src_gb: number; out_gb: number } | null
  run_start: string | null
  recent: string[]
  error?: string
}

declare module 'claude-code' {
  interface PluginState {
    'av1-progress': { status: Shaped<Status | null>; showName: boolean }
  }
}
