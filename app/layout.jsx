import Script from 'next/script';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const documentSource = readFileSync(join(process.cwd(), 'frontend', 'index.html'), 'utf8');
const stylesheets = Array.from(documentSource.matchAll(/<link rel="stylesheet" href="([^"]+)">/g), match => match[1]);

export const metadata = {
  title: 'Easy-Reading',
  description: 'Easy-Reading 阅读与英语学习工作台。',
};

export default function RootLayout({ children }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <head>
        <meta name="theme-color" content="#ffffff" />
        {stylesheets.map(href => <link rel="stylesheet" href={href} key={href} />)}
        <Script src="/theme.js" strategy="beforeInteractive" />
      </head>
      <body>{children}</body>
    </html>
  );
}
