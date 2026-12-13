import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import Script from 'next/script';

const source = readFileSync(join(process.cwd(), 'frontend', 'index.html'), 'utf8');
const body = source.match(/<body>([\s\S]*?)<\/body>/)[1]
  .replace(/<main id="local-preview-link"[\s\S]*?<\/main>/, '')
  .replace('<script type="module" src="/app.js"></script>', '');

export default function ReadingWorkspace() {
  return (
    <>
      <div style={{ display: 'contents' }} dangerouslySetInnerHTML={{ __html: body }} />
      <Script src="/app.js" type="module" crossOrigin="anonymous" strategy="afterInteractive" />
    </>
  );
}
