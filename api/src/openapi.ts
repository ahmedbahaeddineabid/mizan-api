// Writes openapi.json (the API's description) without starting the server: npm run build && npm run openapi
import { writeFileSync } from 'node:fs';
import { NestFactory } from '@nestjs/core';
import type { NestExpressApplication } from '@nestjs/platform-express';
import { AppModule } from './app.module';
import { openApiDocument } from './setup';

async function main() {
  const app = await NestFactory.create<NestExpressApplication>(AppModule, { logger: false });
  const file = process.argv[2] ?? 'openapi.json';
  writeFileSync(file, JSON.stringify(openApiDocument(app), null, 2) + '\n', 'utf8');
  await app.close();
  console.log(`written ${file}`);
}
void main();
