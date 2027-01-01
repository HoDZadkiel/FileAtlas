// main.ts 的第一個 import：router 載入時就會讀取網址，所以要先換掉
import { takeOpenedKey } from './api/key'

takeOpenedKey()
