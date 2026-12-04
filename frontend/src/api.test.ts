import { beforeEach, describe, expect, it } from 'vitest'
import { captureToken, fmtAge, fmtUsd, hasToken } from './api'

describe('token capture', () => {
  beforeEach(() => sessionStorage.clear())
  it('moves the token from the fragment to sessionStorage and clears the URL', () => {
    window.history.replaceState(null, '', '/#token=xnm_DUMMY-test_123')
    captureToken()
    expect(hasToken()).toBe(true)
    expect(window.location.hash).toBe('')
    expect(sessionStorage.getItem('xenarch.token')).toBe('xnm_DUMMY-test_123')
  })
})

describe('formatting', () => {
  it('marks unknown values explicitly', () => {
    expect(fmtUsd(null)).toBe('unknown')
    expect(fmtUsd(0.3456)).toBe('$0.346')
    expect(fmtAge(null)).toBe('never')
  })
})
