import { readFile } from 'node:fs/promises';
import { join } from 'node:path';

const contentTypes = {
  css: 'text/css; charset=utf-8',
  js: 'application/javascript; charset=utf-8',
  html: 'text/html; charset=utf-8',
  png: 'image/png',
  jpg: 'image/jpeg',
  webp: 'image/webp',
  woff2: 'font/woff2',
};

export async function GET(_request, context) {
  const { asset } = await context.params;
  const [folder] = asset;
  const allowed = asset.length === 1 || (asset.length === 2 && ['atlas-assets', 'fonts'].includes(folder));
  const extension = asset.at(-1).split('.').at(-1);
  const type = Object.hasOwn(contentTypes, extension) ? contentTypes[extension] : null;
  if (!allowed || !type || asset.some(part => !/^[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*$/.test(part))) {
    return new Response('Not found', { status: 404 });
  }

  try {
    const content = await readFile(join(process.cwd(), 'frontend', ...asset));
    return new Response(content, {
      headers: {
        'Content-Type': type,
        'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'public, max-age=0, must-revalidate',
      },
    });
  } catch (error) {
    if (['ENOENT', 'ENOTDIR', 'EISDIR'].includes(error.code)) {
      return new Response('Not found', { status: 404 });
    }
    throw error;
  }
}
