import { defineConfig } from 'astro/config';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
    output: 'static',
    site: process.env.SITE_URL || 'http://localhost:8080',
    trailingSlash: 'always',
    vite: { plugins: [tailwindcss()] },
});
