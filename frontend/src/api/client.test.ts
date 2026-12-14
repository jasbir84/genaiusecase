import { describe, expect, it } from 'vitest'
import { ApiError, download, get } from './client'
import { mockFetch } from '../test/utils'

describe('api client', () => {
  it('turns FastAPI errors into ApiError with the detail message', async () => {
    mockFetch({ 'GET /x': { status: 415, body: { detail: 'Unsupported format' } } })
    await expect(get('/x')).rejects.toMatchObject({ status: 415, message: 'Unsupported format' })
  })

  it('reads detail.message objects and the 409 latest_version_id', async () => {
    mockFetch({
      'GET /a': { status: 422, body: { detail: { message: 'Encrypted file', file_id: 'f1' } } },
      'GET /b': { status: 409, body: { detail: 'conflict', latest_version_id: 'v9' } },
    })
    await expect(get('/a')).rejects.toMatchObject({ message: 'Encrypted file' })
    const err = await get('/b').catch((e) => e as ApiError)
    expect((err as ApiError).latestVersionId).toBe('v9')
  })

  it('downloads blobs', async () => {
    mockFetch({ 'GET /f': { body: { ok: true } } })
    const b = await download('/f')
    expect(b).toBeInstanceOf(Blob)
  })
})
