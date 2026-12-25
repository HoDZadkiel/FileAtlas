// 元件測試直接用正式的繁體中文語言檔（執行時由 startI18n 從伺服器載入）。
import { readFileSync } from 'node:fs'
import { useTexts, type Texts } from './src/i18n'

const read = (ns: string): Texts => JSON.parse(readFileSync(`../fileatlas/locales/zh-Hant/${ns}.json`, 'utf-8'))
useTexts('zh-Hant', Object.fromEntries(['common', 'ui', 'app'].map((ns) => [ns, read(ns)])))
