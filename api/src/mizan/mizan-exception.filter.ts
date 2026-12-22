import { ArgumentsHost, Catch, ExceptionFilter, HttpException, Logger } from '@nestjs/common';
import type { Response } from 'express';
import { MESSAGES } from './mizan.error';

const CODES: Record<number, [string, string]> = {
  400: ['invalid_request', 'الطلب غير صحيح.'],
  401: ['unauthorized', MESSAGES.unauthorized],
  403: ['forbidden', 'غير مسموح.'],
  404: ['not_found', 'المسار غير موجود.'],
  405: ['method_not_allowed', 'الطريقة غير مسموحة.'],
  413: ['too_large', 'الطلب أكبر من المسموح.'],
  415: ['unsupported_media_type', 'أرسل الطلب بصيغة JSON.'],
  429: ['too_many_requests', 'طلبات كثيرة؛ حاول بعد قليل.'],
};

/**
 * Every error in one format, {"error": {"code", "message", "details"?}}, the engine's own included
 * (MizanApiError). Validation problems are listed in `details`, in English, for developers.
 */
@Catch()
export class MizanExceptionFilter implements ExceptionFilter {
  private readonly logger = new Logger('Mizan');

  catch(exception: unknown, host: ArgumentsHost): void {
    const res = host.switchToHttp().getResponse<Response>();
    if (res.headersSent) {
      res.end(); // a stream already started: nothing more can be sent
      return;
    }
    let status = 500;
    let body: unknown = { error: { code: 'internal_error', message: MESSAGES.internal } };
    if (exception instanceof HttpException) {
      status = exception.getStatus();
      const given = exception.getResponse() as { error?: unknown; message?: unknown };
      if (given && typeof given === 'object' && given.error && typeof given.error === 'object') {
        body = given; // already in the API's format
      } else if (status === 400 && exception.cause instanceof SyntaxError) {
        body = { error: { code: 'invalid_json', message: 'جسم الطلب ليس JSON صحيحاً.' } }; // body-parser
      } else {
        const [code, message] = CODES[status] ?? ['error', 'تعذّر تنفيذ الطلب.'];
        const details = Array.isArray(given?.message) ? given.message.map(String) : undefined;
        body = { error: { code, message, ...(details ? { details } : {}) } };
      }
    } else if (isBodyParserError(exception)) {
      status = exception.status;
      const [code, message] =
        exception.type === 'entity.parse.failed' ? ['invalid_json', 'جسم الطلب ليس JSON صحيحاً.'] : CODES[status] ?? CODES[400];
      body = { error: { code, message } };
    } else {
      this.logger.error(exception instanceof Error ? exception.stack ?? exception.message : String(exception));
    }
    res.status(status).setHeader('Cache-Control', 'no-store');
    res.json(body);
  }
}

function isBodyParserError(e: unknown): e is { status: number; type: string } {
  return !!e && typeof e === 'object' && typeof (e as any).status === 'number' && typeof (e as any).type === 'string';
}
