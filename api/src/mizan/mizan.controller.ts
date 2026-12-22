import { Body, Controller, Get, Header, Headers, HttpCode, Param, Post, Query, Res, UseGuards, applyDecorators } from '@nestjs/common';
import {
  ApiBearerAuth,
  ApiBody,
  ApiHeader,
  ApiOkResponse,
  ApiOperation,
  ApiParam,
  ApiProduces,
  ApiQuery,
  ApiResponse,
  ApiSecurity,
  ApiTags,
} from '@nestjs/swagger';
import type { Response as ExpressResponse } from 'express';
import { MizanEngineClient } from './mizan-engine.client';
import { MizanApiError } from './mizan.error';
import { ApiKeyGuard, ConsultationIdPipe, Public, UserId } from './mizan.guards';
import { AnswerDto, CreateConsultationDto, LawyersQueryDto, MessageDto, PaperQueryDto, SearchQueryDto } from './dto/requests';
import { Consultation, EngineList, ErrorBody, Health, LawList, LawyerList, SearchResult } from './dto/responses';

export const API_VERSION = '1.0.0';

const ERRORS: Record<number, string> = {
  400: 'Invalid request (invalid_request, invalid_engine, invalid_answers, missing_user, ...)',
  401: 'Missing or wrong API key (unauthorized)',
  404: 'Unknown or expired consultation (not_found)',
  409: 'Nothing to answer or upgrade (no_pending_questions, nothing_to_upgrade)',
  429: 'Claude limit reached, engine claude only (daily_budget_reached, user_daily_limit)',
  502: 'Claude failed, engine claude only (claude_failed)',
  503: 'Claude not configured, engine claude only (claude_not_configured); or the engine is down (engine_unavailable)',
};

function Errors(...statuses: number[]) {
  return applyDecorators(...statuses.map((status) => ApiResponse({ status, description: ERRORS[status], type: ErrorBody })));
}

const STREAM_DOC =
  ' Add ?stream=1 (or Accept: text/event-stream) to receive server-sent events instead: progress, partial ' +
  "(Claude's paper as it is written), paper, then done (the consultation, as without streaming) or error.";

/** Streamed calls: ?stream=1 or Accept: text/event-stream. */
function Streamable() {
  return applyDecorators(
    ApiQuery({ name: 'stream', required: false, enum: ['0', '1'], description: 'Server-sent events (see docs/streaming.md).' }),
    ApiProduces('application/json', 'text/event-stream'),
  );
}

const wantsStream = (stream?: string, accept?: string) => stream === '1' || (accept ?? '').includes('text/event-stream');

@ApiTags('Mizan')
@ApiBearerAuth()
@ApiSecurity('apiKey')
@ApiHeader({
  name: 'X-User-Id',
  required: true,
  description: "Your platform's id of the person. Consultations and the daily Claude limit belong to it.",
})
@UseGuards(ApiKeyGuard)
@Controller('v1')
export class MizanController {
  constructor(private readonly mizan: MizanEngineClient) {}

  // -- consultations ------------------------------------------------------------------------------

  @Post('consultations')
  @HttpCode(200)
  @ApiOperation({
    summary: "Start a consultation from the person's description",
    description:
      'Returns the questions to ask (status questions), the paper directly when nothing needs asking (status answered), ' +
      'or an article\'s text for «ما نص المادة …؟» (status article). Choose the engine with `engine` (the switcher).' +
      STREAM_DOC,
  })
  @Streamable()
  @ApiOkResponse({ type: Consultation })
  @Errors(400, 401, 429, 503)
  create(
    @UserId() user: string,
    @Body() body: CreateConsultationDto,
    @Query('stream') stream?: string,
    @Headers('accept') accept?: string,
  ): Promise<Consultation | Response> {
    return wantsStream(stream, accept)
      ? this.mizan.createConsultationStream(user, body)
      : this.mizan.createConsultation(user, body);
  }

  @Get('consultations/:id')
  @ApiOperation({ summary: 'The consultation so far (questions, papers)' })
  @ApiParam({ name: 'id', example: 'c_3f2a9b1c0d4e5f6a7b8c' })
  @ApiOkResponse({ type: Consultation })
  @Errors(401, 404)
  get(@UserId() user: string, @Param('id', ConsultationIdPipe) id: string): Promise<Consultation> {
    return this.mizan.getConsultation(user, id);
  }

  @Post('consultations/:id/answers')
  @HttpCode(200)
  @ApiOperation({
    summary: 'Answer the pending questions (or skip them)',
    description:
      'answers: a list in question order, or an object keyed by question index; empty answers mean "not known". ' +
      'Returns the paper (status answered), or, when Claude wrote the questions and the case is still unclear, one more ' +
      'shorter round of questions (status questions, round 2). If the paper fails, the questions stay pending: send ' +
      'the same answers again, or with another engine.' +
      STREAM_DOC,
  })
  @ApiParam({ name: 'id' })
  @Streamable()
  @ApiOkResponse({ type: Consultation })
  @Errors(400, 401, 404, 409, 429, 502, 503)
  answer(
    @UserId() user: string,
    @Param('id', ConsultationIdPipe) id: string,
    @Body() body: AnswerDto,
    @Query('stream') stream?: string,
    @Headers('accept') accept?: string,
  ): Promise<Consultation | Response> {
    return wantsStream(stream, accept) ? this.mizan.answerStream(user, id, body) : this.mizan.answer(user, id, body);
  }

  @Post('consultations/:id/messages')
  @HttpCode(200)
  @ApiOperation({
    summary: 'A follow-up question about the same case',
    description:
      'Adds a paper answering the follow-up. «ما نص المادة …؟» is answered from the law library (status article). ' +
      'While questions are pending, the text is taken as more details and the paper is written.' +
      STREAM_DOC,
  })
  @ApiParam({ name: 'id' })
  @Streamable()
  @ApiOkResponse({ type: Consultation })
  @Errors(400, 401, 404, 429, 502, 503)
  message(
    @UserId() user: string,
    @Param('id', ConsultationIdPipe) id: string,
    @Body() body: MessageDto,
    @Query('stream') stream?: string,
    @Headers('accept') accept?: string,
  ): Promise<Consultation | Response> {
    return wantsStream(stream, accept) ? this.mizan.messageStream(user, id, body) : this.mizan.message(user, id, body);
  }

  @Post('consultations/:id/upgrade')
  @HttpCode(200)
  @ApiOperation({
    summary: "Claude's full analysis of the case Mizan's engine answered",
    description: 'Available when the consultation says upgrade_available: true. Paid; counts in the daily limits.' + STREAM_DOC,
  })
  @ApiParam({ name: 'id' })
  @ApiBody({ required: false, schema: { type: 'object' } })
  @Streamable()
  @ApiOkResponse({ type: Consultation })
  @Errors(401, 404, 409, 429, 502, 503)
  upgrade(
    @UserId() user: string,
    @Param('id', ConsultationIdPipe) id: string,
    @Query('stream') stream?: string,
    @Headers('accept') accept?: string,
  ): Promise<Consultation | Response> {
    return wantsStream(stream, accept) ? this.mizan.upgradeStream(user, id) : this.mizan.upgrade(user, id);
  }

  @Get('consultations/:id/paper.html')
  @Header('Content-Type', 'text/html; charset=utf-8')
  @Header('Cache-Control', 'no-store')
  @ApiOperation({ summary: 'A paper as a full HTML page (for a web view or a print/PDF)' })
  @ApiParam({ name: 'id' })
  @ApiProduces('text/html')
  @ApiOkResponse({ description: 'text/html', schema: { type: 'string' } })
  @Errors(401, 404)
  paperHtml(@UserId() user: string, @Param('id', ConsultationIdPipe) id: string, @Query() query: PaperQueryDto): Promise<string> {
    return this.mizan.paperHtml(user, id, query.n);
  }

  // -- engines and library ------------------------------------------------------------------------

  @Get('engines')
  @ApiOperation({
    summary: "The engine switcher's choices for this user",
    description: "mizan, auto and claude, each with an Arabic name and description, and whether it can be used now " +
      "(Claude's daily limits).",
  })
  @ApiOkResponse({ type: EngineList })
  @Errors(401)
  engines(@UserId() user: string): Promise<EngineList> {
    return this.mizan.engines(user);
  }

  @Get('lawyers')
  @ApiOperation({ summary: "The platform's lawyers for an area and a city" })
  @ApiOkResponse({ type: LawyerList })
  @Errors(400, 401)
  lawyers(@UserId() user: string, @Query() query: LawyersQueryDto): Promise<LawyerList> {
    return this.mizan.lawyers(user, query);
  }

  @Get('search')
  @ApiOperation({ summary: 'Search the court rulings and the articles of law' })
  @ApiOkResponse({ type: SearchResult })
  @Errors(400, 401)
  search(@UserId() user: string, @Query() query: SearchQueryDto): Promise<SearchResult> {
    return this.mizan.search(user, query);
  }

  @Get('laws')
  @ApiOperation({ summary: 'The laws in the library' })
  @ApiOkResponse({ type: LawList })
  @Errors(401)
  laws(@UserId() user: string): Promise<LawList> {
    return this.mizan.laws(user);
  }

  // -- open routes --------------------------------------------------------------------------------

  @Public()
  @Get('paper.css')
  @Header('Content-Type', 'text/css; charset=utf-8')
  @Header('Cache-Control', 'public, max-age=3600')
  @ApiOperation({ summary: "The stylesheet for the papers' html (no key needed)" })
  @ApiProduces('text/css')
  @ApiOkResponse({ description: 'text/css', schema: { type: 'string' } })
  paperCss(): Promise<string> {
    return this.mizan.paperCss();
  }

  @Public()
  @Get('health')
  @ApiOperation({ summary: 'This API and the engine behind it (no key needed)' })
  @ApiOkResponse({ type: Health })
  @ApiResponse({ status: 503, type: Health, description: 'The engine cannot be reached' })
  async health(@Res({ passthrough: true }) res: ExpressResponse): Promise<Health> {
    const api = { name: 'mizan-api', version: API_VERSION };
    try {
      return { ok: true, api, engine: await this.mizan.health() };
    } catch (err) {
      res.status(503);
      const error = err instanceof MizanApiError ? (err.getResponse() as ErrorBody).error : undefined;
      return { ok: false, api, engine: null, error };
    }
  }
}
