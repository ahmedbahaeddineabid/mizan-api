import { Logger } from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import type { NestExpressApplication } from '@nestjs/platform-express';
import { AppModule } from './app.module';
import { MIZAN_OPTIONS } from './mizan';
import type { MizanOptions } from './mizan';
import { configureApp } from './setup';

async function bootstrap() {
  const app = await NestFactory.create<NestExpressApplication>(AppModule);
  configureApp(app);
  const server = app.getHttpServer();
  server.requestTimeout = 10 * 60 * 1000; // a Claude paper takes minutes when not streamed
  server.headersTimeout = 65 * 1000;
  const port = Number(process.env.PORT ?? 3000);
  const host = process.env.HOST ?? '0.0.0.0';
  await app.listen(port, host);
  const options = app.get<MizanOptions>(MIZAN_OPTIONS);
  const logger = new Logger('Mizan');
  logger.log(`Mizan API on http://${host}:${port}  (docs: /docs, OpenAPI: /openapi.json)`);
  logger.log(`engine: ${options.engineUrl}${options.engineKey ? ' (with its key)' : ''}`);
  if (!options.apiKeys.length) {
    logger.warn('API_KEYS is empty: any caller can use this API. Set it before going public.');
  }
}
void bootstrap();
