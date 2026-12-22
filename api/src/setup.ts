import { Logger, ValidationPipe } from '@nestjs/common';
import type { NestExpressApplication } from '@nestjs/platform-express';
import { DocumentBuilder, SwaggerModule } from '@nestjs/swagger';
import type { OpenAPIObject } from '@nestjs/swagger';
import type { NextFunction, Request, Response } from 'express';
import { API_VERSION, MizanExceptionFilter } from './mizan';

export const DESCRIPTION = `
Arabic consultations on Saudi law for your platform's users. The person describes the problem; Mizan asks the
questions the ruling turns on; they answer; Mizan writes a consultation paper grounded in the official article
texts and published court rulings, and suggests lawyers.

**Engines (the switcher)**, chosen per request with \`engine\`:

- \`mizan\`: Mizan's own engine. Free.
- \`claude\`: Claude's full analysis of the person's facts. Paid; limited per user per day.
- \`auto\`: Mizan's engine first; Claude only when Mizan's library does not cover the case. Never fails on
  Claude's limits: it then answers with Mizan's engine. Each paper's \`routing\` says which engine wrote it and why.

**Every call** sends the API key (\`Authorization: Bearer <key>\` or \`X-Api-Key\`) and \`X-User-Id\`.
Errors are always \`{"error": {"code", "message"}}\`; \`message\` is Arabic and can be shown to the user.

Full guide: the docs/ folder of the package.
`;

/** The OpenAPI description (served at /openapi.json, rendered at /docs). */
export function openApiDocument(app: NestExpressApplication): OpenAPIObject {
  const config = new DocumentBuilder()
    .setTitle('Mizan API')
    .setDescription(DESCRIPTION)
    .setVersion(API_VERSION)
    .addBearerAuth()
    .addApiKey({ type: 'apiKey', in: 'header', name: 'X-Api-Key' }, 'apiKey')
    .build();
  return SwaggerModule.createDocument(app, config);
}

/** Everything main.ts sets up, shared with the tests so they run the same app. */
export function configureApp(app: NestExpressApplication, options: { logRequests?: boolean } = {}): void {
  app.useBodyParser('json', { limit: '64kb' });
  const origins = (process.env.CORS_ORIGINS ?? '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  if (origins.length) {
    app.enableCors({
      origin: origins.includes('*') ? true : origins,
      methods: ['GET', 'POST', 'OPTIONS'],
      allowedHeaders: ['Authorization', 'X-Api-Key', 'X-User-Id', 'Content-Type', 'Accept'],
      maxAge: 600,
    });
  }
  if (options.logRequests ?? process.env.LOG_REQUESTS !== '0') {
    // method, path and status only: never bodies, user ids or keys
    const logger = new Logger('HTTP');
    app.use((req: Request, res: Response, next: NextFunction) => {
      const started = Date.now();
      res.on('finish', () => logger.log(`${req.method} ${req.path} ${res.statusCode} ${Date.now() - started}ms`));
      next();
    });
  }
  app.useGlobalPipes(new ValidationPipe({ whitelist: true, transform: true }));
  app.useGlobalFilters(new MizanExceptionFilter());
  const document = openApiDocument(app);
  SwaggerModule.setup('docs', app, () => document, {
    jsonDocumentUrl: 'openapi.json',
    customSiteTitle: 'Mizan API',
  });
  app.enableShutdownHooks();
}
