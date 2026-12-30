// Keep every PDF resource local, including the CMaps used by CJK documents.
import { cpSync } from 'node:fs'
for (const folder of ['cmaps', 'standard_fonts', 'wasm', 'iccs', 'LICENSE']) {
  cpSync('node_modules/pdfjs-dist/' + folder, 'dist/pdfjs/' + folder, { recursive:true })
}
// Serve the module with the standard JavaScript MIME type on the local Nginx image.
cpSync('node_modules/pdfjs-dist/build/pdf.worker.min.mjs', 'dist/pdfjs/pdf.worker.js')
