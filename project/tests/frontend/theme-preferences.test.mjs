import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { THEME_STORAGE_KEY, readThemePreference, resolveTheme, initializeTheme, setThemePreference, getThemePreference, subscribeTheme } from '../../frontend/src/theme-preferences.ts'
import { manualLinkHref } from '../../frontend/src/utils.ts'

const html = readFileSync(new URL('../../frontend/index.html', import.meta.url), 'utf8')
const bootstrap = html.match(/<script>([\s\S]*?)<\/script>/)[1]

function firstFrame(saved, dark, unavailable = false) {
  const root = { dataset: {}, style: {} }
  const meta = {}
  runInNewContext(bootstrap, {
    localStorage: { getItem: () => { if (unavailable) throw new Error('Storage unavailable'); return saved } },
    matchMedia: () => ({ matches: dark }),
    document: { documentElement: root, querySelector: () => ({ setAttribute: (key, value) => { meta[key] = value } }) },
  })
  return { root, meta }
}

test('首次使用即使系统深色仍保持现有浅色，脚本先于应用执行', () => {
  assert.equal(firstFrame(null, true).root.dataset.theme, 'light')
  assert.equal(firstFrame(null, true).root.style.colorScheme, 'light')
  assert.ok(html.indexOf('research-hub.theme') < html.indexOf('src="/src/main.tsx"'))
})

test('已保存主题在首帧生效，跟随系统按实际系统配色解析', () => {
  for (const preference of ['light', 'dark', 'system']) {
    for (const dark of [false, true]) {
      const frame = firstFrame(preference, dark)
      assert.equal(frame.root.dataset.theme, resolveTheme(preference, dark))
      assert.equal(frame.root.dataset.themePreference, preference)
      assert.equal(frame.meta.content, frame.root.dataset.theme === 'dark' ? '#1f1f1f' : '#ffffff')
    }
  }
})

test('无效或不可用的本地存储安全回到浅色', () => {
  assert.equal(readThemePreference({ getItem: () => 'invalid' }), 'light')
  assert.equal(readThemePreference({ getItem: () => { throw new Error('Storage unavailable') } }), 'light')
  assert.equal(firstFrame('invalid', true).root.dataset.theme, 'light')
  assert.equal(firstFrame('dark', true, true).root.dataset.theme, 'light')
})

test('主题实时切换、系统变化与跨窗口设置保持同步，仅写入枚举值', () => {
  const values = new Map()
  const writes = []
  const root = { dataset: {}, style: {} }
  const events = {}
  const media = { matches: true, addEventListener: (name, callback) => { events.media = callback } }
  globalThis.document = { documentElement: root, querySelector: () => ({ setAttribute() {} }) }
  globalThis.window = {
    location: { origin: 'http://127.0.0.1:8765' },
    localStorage: { getItem: key => values.get(key) ?? null, setItem: (key, value) => { values.set(key, value); writes.push([key, value]) } },
    matchMedia: () => media,
    addEventListener: (name, callback) => { events[name] = callback },
  }
  initializeTheme()
  assert.equal(root.dataset.theme, 'light')
  let notifications = 0
  const unsubscribe = subscribeTheme(() => notifications++)
  setThemePreference('system')
  assert.equal(root.dataset.theme, 'dark')
  media.matches = false; events.media()
  assert.equal(root.dataset.theme, 'light')
  setThemePreference('dark')
  events.media()
  assert.equal(root.dataset.theme, 'dark')
  setThemePreference('invalid')
  assert.equal(getThemePreference(), 'dark')
  values.set(THEME_STORAGE_KEY, 'system'); events.storage({ key: THEME_STORAGE_KEY })
  assert.equal(getThemePreference(), 'system')
  assert.equal(root.dataset.theme, 'light')
  assert.equal(notifications, 3)
  assert.deepEqual(writes, [[THEME_STORAGE_KEY, 'system'], [THEME_STORAGE_KEY, 'dark']])
  window.localStorage.setItem = () => { throw new Error('Storage unavailable') }
  assert.doesNotThrow(() => setThemePreference('dark'))
  assert.equal(root.dataset.theme, 'dark')
  unsubscribe()
})

test('手册保留页面内路由，外链拒绝可执行协议', () => {
  for (const href of ['#today', '#archive', '#api', '#settings', '#papers?tab=tasks']) assert.equal(manualLinkHref(href), href)
  assert.equal(manualLinkHref('javascript:alert(1)'), undefined)
  assert.equal(manualLinkHref('file:///C:/private'), undefined)
  assert.equal(manualLinkHref('https://arxiv.org/'), 'https://arxiv.org/')
})
