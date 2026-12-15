'use strict';
// Private stdio codec. No paths or JSON interpretation. DeepSeek compresses
// multiple independent frames in a single file. A partial frame fails closed.
const fs = require('node:fs');
const { zstdDecompressSync } = require('node:zlib');
const LIMIT = 24 * 1024 * 1024;
try {
  const input = fs.readFileSync(0);
  let pos = 0, total = 0;
  const output = [];
  for (let frame = 0; pos < input.length; frame++) {
    if (frame >= 16384 || total >= LIMIT) throw new Error();
    const { buffer, engine } = zstdDecompressSync(input.subarray(pos), {
      info: true, maxOutputLength: LIMIT - total,
    });
    if (!(engine.bytesWritten > 0 && engine.bytesWritten <= input.length - pos)) throw new Error();
    pos += engine.bytesWritten;
    total += buffer.length;
    output.push(buffer);
  }
  process.stdout.write(Buffer.concat(output, total));
} catch {
  process.exitCode = 1;
}
