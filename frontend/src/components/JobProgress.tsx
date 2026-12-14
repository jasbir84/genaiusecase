import { useEffect, useState } from 'react'
import { jobs } from '../api'
import type { Job } from '../api/types'

const DONE = new Set(['SUCCEEDED', 'COMPLETED', 'DONE', 'FAILED'])

/** Polls a job until it finishes and shows progress, with a resume button on failure. */
export function JobProgress({ jobId, intervalMs = 2000, onChange }: { jobId: string; intervalMs?: number; onChange?: (j: Job) => void }) {
  const [job, setJob] = useState<Job>()
  const [err, setErr] = useState<string>()
  useEffect(() => {
    let stop = false
    let timer: ReturnType<typeof setTimeout>
    const tick = async () => {
      try {
        const j = await jobs.get(jobId)
        if (stop) return
        setJob(j)
        onChange?.(j)
        if (!DONE.has(j.status.toUpperCase())) timer = setTimeout(tick, intervalMs)
      } catch (e) {
        if (!stop) setErr(e instanceof Error ? e.message : 'Could not load job')
      }
    }
    void tick()
    return () => { stop = true; clearTimeout(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, intervalMs])
  const resume = async () => {
    try {
      setJob(await jobs.resume(jobId))
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not resume')
    }
  }
  if (err) return <span role="alert" className="error">{err}</span>
  if (!job) return <span>Loading progress…</span>
  const pct = job.total > 0 ? Math.round((job.progress / job.total) * 100) : 0
  return (
    <span className="job">
      <progress max={job.total || 1} value={job.progress} aria-label="Job progress" />
      {' '}{job.progress}/{job.total} ({pct}%) {job.status}
      {job.status.toUpperCase() === 'FAILED' && (
        <>
          {' '}<span className="error">{job.error}</span>
          {' '}<button onClick={resume}>Resume</button>
        </>
      )}
    </span>
  )
}
