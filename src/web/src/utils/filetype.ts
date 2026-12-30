// 容量圖的檔案類型：依副檔名分成少數幾類，類別再多顏色就分不清楚（色盲也要能分辨）。
const TYPES = {
  image: 'jpg jpeg png gif webp bmp tif tiff svg ico heic heif avif raw cr2 cr3 nef arw dng psd ai xcf kra',
  media: 'mp4 mkv avi mov wmv webm m4v mpg mpeg m2ts flv 3gp vob mp3 wav flac aac ogg oga opus m4a wma aiff mid midi',
  document: 'pdf doc docx docm odt rtf txt md rst tex epub mobi azw3 xls xlsx xlsm ods csv tsv ppt pptx pptm odp pages numbers key',
  archive: 'zip rar 7z tar gz tgz bz2 xz zst cab iso img dmg vhd vhdx vmdk vdi qcow2 ova exe msi msix apk ipa deb rpm appimage jar whl',
  code: 'py js mjs cjs ts jsx tsx vue css scss html htm xml json jsonl yaml yml toml ini cfg conf sh bat cmd ps1 c h cpp hpp cc cs java kt go rs rb php swift lua r sql db sqlite sqlite3 mdb accdb parquet log ipynb',
} as const

export type FileType = keyof typeof TYPES | 'other'

const BY_EXT = new Map<string, FileType>()
for (const [type, list] of Object.entries(TYPES)) for (const ext of list.split(' ')) BY_EXT.set(ext, type as FileType)

export const FILE_TYPES: FileType[] = [...(Object.keys(TYPES) as FileType[]), 'other']

export function fileType(ext: string | null | undefined): FileType {
  return BY_EXT.get((ext ?? '').toLowerCase().replace(/^\./, '')) ?? 'other'
}
