import { Inject, Injectable, Logger } from '@nestjs/common';
import { MESSAGES, MizanApiError } from './mizan.error';
import { MIZAN_OPTIONS } from './mizan.options';
import type { MizanOptions } from './mizan.options';
import type {
  Consultation,
  EngineHealth,
  EngineId,
  EngineList,
  LawList,
  LawyerList,
  MizanEvent,
  SearchResult,
} from './dto/responses';

export interface CreateConsultationBody {
  description: string;
  engine?: EngineId;
}

export interface AnswerBody {
  answers?: string[] | Record<string, string>;
  extra?: string;
  city?: string;
  skip?: boolean;
  engine?: EngineId;
}

export interface MessageBody {
  text: string;
  engine?: EngineId;
}

interface Call {
  user?: string;
  body?: unknown;
  query?: Record<string, string | number | undefined>;
  accept?: string;
}

const STREAM_HEADERS = {
  'Content-Type': 'text/event-stream; charset=utf-8',
  'Cache-Control': 'no-store',
  'X-Accel-Buffering': 'no', // nginx: do not buffer the events
};

/**
 * Client of the Mizan engine (the Python service). Every method takes the platform's user id first:
 * consultations, and the daily Claude limits, belong to it.
 *
 * Inject it in your own services to call Mizan from your backend:
 *
 *   constructor(private readonly mizan: MizanEngineClient) {}
 *   const c = await this.mizan.createConsultation(user.id, { description, engine: 'auto' });
 *
 * Errors are thrown as MizanApiError (an HttpException in the API's error format).
 */
@Injectable()
export class MizanEngineClient {
  private readonly logger = new Logger('MizanEngine');

  constructor(@Inject(MIZAN_OPTIONS) private readonly options: MizanOptions) {}

  // -- consultations ------------------------------------------------------------------------------

  /** Start a consultation: questions to ask (status "questions"), or the paper/article directly. */
  createConsultation(user: string, body: CreateConsultationBody): Promise<Consultation> {
    return this.json('POST', '/v1/consultations', { user, body });
  }

  getConsultation(user: string, id: string): Promise<Consultation> {
    return this.json('GET', `/v1/consultations/${encodeURIComponent(id)}`, { user });
  }

  /** Answer the pending questions (or skip them): the paper, or (rarely) one more round of questions. */
  answer(user: string, id: string, body: AnswerBody): Promise<Consultation> {
    return this.json('POST', `/v1/consultations/${encodeURIComponent(id)}/answers`, { user, body });
  }

  /** A follow-up question about the same case. */
  message(user: string, id: string, body: MessageBody): Promise<Consultation> {
    return this.json('POST', `/v1/consultations/${encodeURIComponent(id)}/messages`, { user, body });
  }

  /** Claude's full analysis of the case Mizan's engine answered (when upgrade_available). */
  upgrade(user: string, id: string): Promise<Consultation> {
    return this.json('POST', `/v1/consultations/${encodeURIComponent(id)}/upgrade`, { user });
  }

  // -- the same calls, streamed (server-sent events) ----------------------------------------------

  /** As createConsultation, as a stream of events (a web Response: return it from a route to pass it on). */
  createConsultationStream(user: string, body: CreateConsultationBody): Promise<Response> {
    return this.stream('/v1/consultations', { user, body });
  }

  answerStream(user: string, id: string, body: AnswerBody): Promise<Response> {
    return this.stream(`/v1/consultations/${encodeURIComponent(id)}/answers`, { user, body });
  }

  messageStream(user: string, id: string, body: MessageBody): Promise<Response> {
    return this.stream(`/v1/consultations/${encodeURIComponent(id)}/messages`, { user, body });
  }

  upgradeStream(user: string, id: string): Promise<Response> {
    return this.stream(`/v1/consultations/${encodeURIComponent(id)}/upgrade`, { user });
  }

  /**
   * The events of a streamed call, parsed, for a backend that reads them itself:
   *
   *   for await (const e of MizanEngineClient.events(await mizan.answerStream(user, id, body))) { ... }
   */
  static async *events(response: Response): AsyncGenerator<MizanEvent> {
    if (!response.body) {
      return;
    }
    const decoder = new TextDecoder();
    let buffer = '';
    for await (const chunk of response.body as unknown as AsyncIterable<Uint8Array>) {
      buffer += decoder.decode(chunk, { stream: true });
      let end: number;
      while ((end = buffer.indexOf('\n\n')) >= 0) {
        const block = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        let event = 'message';
        const data: string[] = [];
        for (const line of block.split('\n')) {
          if (line.startsWith('event:')) event = line.slice(6).trim();
          else if (line.startsWith('data:')) data.push(line.slice(5).trim());
        }
        if (data.length) {
          yield { event: event as MizanEvent['event'], data: JSON.parse(data.join('\n')) };
        }
      }
    }
  }

  // -- library ------------------------------------------------------------------------------------

  /** The engine switcher's choices for this user (mizan, auto, claude), with Claude's availability. */
  engines(user: string): Promise<EngineList> {
    return this.json('GET', '/v1/engines', { user });
  }

  /** A paper as a full HTML page (n: paper number, default the last). */
  paperHtml(user: string, id: string, n?: number): Promise<string> {
    return this.text('GET', `/v1/consultations/${encodeURIComponent(id)}/paper.html`, { user, query: { n } });
  }

  /** The stylesheet for the papers' html. */
  paperCss(): Promise<string> {
    return this.text('GET', '/v1/paper.css', {});
  }

  lawyers(user: string, query: { area?: string; city?: string } = {}): Promise<LawyerList> {
    return this.json('GET', '/v1/lawyers', { user, query });
  }

  search(user: string, query: { q: string; kind?: string; k?: number }): Promise<SearchResult> {
    return this.json('GET', '/v1/search', { user, query });
  }

  laws(user: string): Promise<LawList> {
    return this.json('GET', '/v1/laws', { user });
  }

  health(): Promise<EngineHealth> {
    return this.json('GET', '/v1/health', {});
  }

  // -- plumbing -----------------------------------------------------------------------------------

  private async json<T>(method: string, path: string, call: Call): Promise<T> {
    const res = await this.request(method, path, call);
    if (!res.ok) {
      throw await this.toError(res);
    }
    return (await res.json()) as T;
  }

  private async text(method: string, path: string, call: Call): Promise<string> {
    const res = await this.request(method, path, { ...call, accept: 'text/html, text/css, */*' });
    if (!res.ok) {
      throw await this.toError(res);
    }
    return res.text();
  }

  private async stream(path: string, call: Call): Promise<Response> {
    const res = await this.request('POST', path, { ...call, query: { stream: 1 }, accept: 'text/event-stream' });
    if (!res.ok) {
      throw await this.toError(res);
    }
    return new Response(res.body, { status: 200, headers: STREAM_HEADERS });
  }

  private async request(method: string, path: string, call: Call): Promise<Response> {
    const url = new URL(this.options.engineUrl + path);
    for (const [k, v] of Object.entries(call.query ?? {})) {
      if (v !== undefined && v !== '') url.searchParams.set(k, String(v));
    }
    const headers: Record<string, string> = { Accept: call.accept ?? 'application/json' };
    if (this.options.engineKey) headers.Authorization = `Bearer ${this.options.engineKey}`;
    if (call.user) headers['X-User-Id'] = call.user;
    let body: string | undefined;
    if (call.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(call.body);
    }
    try {
      return await fetch(url, { method, headers, body, signal: AbortSignal.timeout(this.options.timeoutMs) });
    } catch (err) {
      if ((err as Error).name === 'TimeoutError') {
        throw new MizanApiError(504, 'engine_timeout', MESSAGES.engineTimeout);
      }
      this.logger.warn(`engine not reachable at ${this.options.engineUrl}: ${(err as Error).message}`);
      throw new MizanApiError(503, 'engine_unavailable', MESSAGES.engineUnavailable);
    }
  }

  private async toError(res: Response): Promise<MizanApiError> {
    let code = 'engine_error';
    let message: string = MESSAGES.internal;
    try {
      const body = (await res.json()) as { error?: { code?: string; message?: string } };
      code = body.error?.code ?? code;
      message = body.error?.message ?? message;
    } catch {
      // not JSON: keep the generic error
    }
    if (res.status === 401) {
      // the engine refused this API's key: a setup problem here, not the caller's key
      this.logger.error('the engine refused MIZAN_ENGINE_KEY (it must be one of the engine\'s MIZAN_API_KEYS)');
      return new MizanApiError(502, 'engine_auth_failed', MESSAGES.engineUnavailable);
    }
    return new MizanApiError(res.status, code, message);
  }
}
