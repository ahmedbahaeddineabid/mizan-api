import {
  CanActivate,
  ExecutionContext,
  Inject,
  Injectable,
  PipeTransform,
  SetMetadata,
  createParamDecorator,
} from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import { createHash, timingSafeEqual } from 'node:crypto';
import type { Request } from 'express';
import { MESSAGES, MizanApiError } from './mizan.error';
import { MIZAN_OPTIONS } from './mizan.options';
import type { MizanOptions } from './mizan.options';

const IS_PUBLIC = 'mizan:public';

/** A route any caller may use without a key (health, the papers' stylesheet). */
export const Public = () => SetMetadata(IS_PUBLIC, true);

const digest = (key: string) => createHash('sha256').update(key).digest();

/** The caller's key, as Authorization: Bearer <key> or X-Api-Key: <key>, against API_KEYS. */
@Injectable()
export class ApiKeyGuard implements CanActivate {
  private readonly keys: Buffer[];

  constructor(
    private readonly reflector: Reflector,
    @Inject(MIZAN_OPTIONS) options: MizanOptions,
  ) {
    this.keys = options.apiKeys.map(digest);
  }

  canActivate(context: ExecutionContext): boolean {
    if (this.reflector.getAllAndOverride<boolean>(IS_PUBLIC, [context.getHandler(), context.getClass()])) {
      return true;
    }
    if (!this.keys.length) {
      return true; // no API_KEYS: development
    }
    const req = context.switchToHttp().getRequest<Request>();
    const auth = req.headers.authorization ?? '';
    const header = req.headers['x-api-key'];
    const given = auth.toLowerCase().startsWith('bearer ')
      ? auth.slice(7).trim()
      : (Array.isArray(header) ? header[0] : header ?? '').trim();
    const hash = digest(given);
    if (given && this.keys.some((k) => timingSafeEqual(k, hash))) {
      return true;
    }
    throw new MizanApiError(401, 'unauthorized', MESSAGES.unauthorized);
  }
}

/** X-User-Id: the platform's id of the person (at most 128 characters). */
@Injectable()
export class UserIdPipe implements PipeTransform<string | undefined, string> {
  constructor(@Inject(MIZAN_OPTIONS) private readonly options: MizanOptions) {}

  transform(value: string | undefined): string {
    const user = (value ?? '').trim();
    if (user.length > 128) {
      throw new MizanApiError(400, 'invalid_user', 'X-User-Id أطول من 128 حرفاً.');
    }
    if (!user) {
      if (this.options.requireUserId) {
        throw new MizanApiError(400, 'missing_user', 'الترويسة X-User-Id مطلوبة (معرّف المستخدم في منصتك).');
      }
      return 'anonymous';
    }
    return user;
  }
}

const UserIdHeader = createParamDecorator((_: unknown, context: ExecutionContext) => {
  const value = context.switchToHttp().getRequest<Request>().headers['x-user-id'];
  return Array.isArray(value) ? value[0] : value;
});

/** The caller's X-User-Id, checked (see UserIdPipe). */
export const UserId = () => UserIdHeader(UserIdPipe);

/** A consultation id as the engine makes them (c_ + hex); anything else is an unknown consultation. */
@Injectable()
export class ConsultationIdPipe implements PipeTransform<string, string> {
  transform(value: string): string {
    if (!/^c_[0-9a-f]{1,64}$/.test(value)) {
      throw new MizanApiError(404, 'not_found', MESSAGES.notFound);
    }
    return value;
  }
}
