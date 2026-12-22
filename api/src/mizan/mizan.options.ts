import type { ConfigService } from '@nestjs/config';

/** Injection token of the module's settings. */
export const MIZAN_OPTIONS = Symbol('MIZAN_OPTIONS');

export interface MizanOptions {
  /** Base URL of the Mizan engine (the Python service), e.g. http://engine:8000 */
  engineUrl: string;
  /** The key the engine expects (the engine's MIZAN_API_KEYS); empty when it needs none */
  engineKey: string;
  /** Longest a call to the engine may take, in milliseconds (a Claude paper takes up to 2-3 minutes) */
  timeoutMs: number;
  /** Keys the callers of this API must send; empty = no key needed (development only) */
  apiKeys: string[];
  /** Reject requests that do not send X-User-Id */
  requireUserId: boolean;
}

const list = (value?: string) =>
  (value ?? '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);

/** The settings from the environment (or .env), with any given in code taking precedence. */
export function resolveOptions(config: ConfigService, overrides: Partial<MizanOptions> = {}): MizanOptions {
  const timeout = Number(config.get<string>('MIZAN_ENGINE_TIMEOUT_MS') ?? 300000);
  return {
    engineUrl: (config.get<string>('MIZAN_ENGINE_URL') || 'http://127.0.0.1:8000').replace(/\/+$/, ''),
    engineKey: config.get<string>('MIZAN_ENGINE_KEY') ?? '',
    timeoutMs: Number.isFinite(timeout) && timeout > 0 ? timeout : 300000,
    apiKeys: list(config.get<string>('API_KEYS')),
    requireUserId: (config.get<string>('REQUIRE_USER_ID') ?? '1').trim() !== '0',
    ...overrides,
  };
}
