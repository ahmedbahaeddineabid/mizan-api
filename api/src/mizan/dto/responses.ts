/**
 * The shapes the API returns. They are TypeScript types for your code and the schemas of the docs (/docs).
 * Field names are snake_case, as the engine sends them.
 */
import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';

export const ENGINE_IDS = ['mizan', 'auto', 'claude'] as const;
/** mizan: Mizan's own engine (free). claude: Claude's full analysis (paid). auto: mizan first, claude when needed. */
export type EngineId = (typeof ENGINE_IDS)[number];

export const ROUTING_REASONS = [
  'requested',
  'upgrade',
  'covered',
  'own_model',
  'not_covered',
  'same_as_case',
  'claude_failed',
  'claude_not_configured',
  'daily_budget_reached',
  'user_daily_limit',
] as const;
export type RoutingReason = (typeof ROUTING_REASONS)[number];

// -- errors -------------------------------------------------------------------------------------

export class ErrorDetail {
  @ApiProperty({ example: 'invalid_engine', description: 'Stable error code: branch on it.' })
  code: string;

  @ApiProperty({ example: 'المحرك يجب أن يكون mizan أو claude أو auto.', description: 'Arabic; can be shown to the user.' })
  message: string;

  @ApiPropertyOptional({ description: 'Streams only: the HTTP status the error would have had.' })
  status?: number;

  @ApiPropertyOptional({ type: [String], description: 'Validation problems, in English, for developers.' })
  details?: string[];
}

export class ErrorBody {
  @ApiProperty({ type: ErrorDetail })
  error: ErrorDetail;
}

// -- the paper's content (report) ---------------------------------------------------------------

export class ReportArticle {
  @ApiProperty({ example: 'نظام المعاملات المدنية' }) law: string;
  @ApiProperty({ example: 338 }) number: number;
  @ApiPropertyOptional({ description: 'The words quoted from the article.' }) quote?: string;

  @ApiPropertyOptional({
    enum: ['ok', 'corrected', 'unverified', 'general'],
    description:
      'Citation check against the official text. ok: the quote matches. corrected: the quote is from another article ' +
      'of the same law and the number was fixed (corrected_from = the number written). unverified: matches no ' +
      'article (show a warning). general: no text attached.',
  })
  check?: 'ok' | 'corrected' | 'unverified' | 'general';

  @ApiPropertyOptional() corrected_from?: number;
}

export class LawPoint {
  @ApiProperty() explain: string;
  @ApiProperty({ type: [ReportArticle] }) articles: ReportArticle[];
  @ApiProperty({ description: 'true: general legal knowledge, no article attached.' }) general_knowledge: boolean;
}

export class CourtPoint {
  @ApiProperty() explain: string;
  @ApiProperty({ type: [Number], description: 'Reference numbers of the rulings (sources.judgments[].ref).' })
  judgments: number[];

  @ApiPropertyOptional({
    enum: ['for', 'partly', 'against', 'not_heard', 'settled', ''],
    description: "Mizan's paper only: how the ruling ended (learned from the judgments).",
  })
  outcome?: string;
}

export class Calculation {
  @ApiProperty() item: string;
  @ApiProperty() method: string;
  @ApiProperty() result: string;
}

export class UnknownFact {
  @ApiProperty() fact: string;
  @ApiProperty({ description: 'What changes depending on that fact.' }) effect: string;
}

export class Step {
  @ApiProperty() action: string;
  @ApiProperty() detail: string;
  @ApiProperty({ description: 'Empty when none.' }) deadline: string;
}

export class Assessment {
  @ApiProperty({
    enum: ['strong', 'conditional', 'weak', 'unclear', 'none'],
    description: "The person's position. none: no assessment (Mizan's library paper never assesses).",
  })
  level: 'strong' | 'conditional' | 'weak' | 'unclear' | 'none';

  @ApiProperty() reason: string;
}

export class LawRef {
  @ApiProperty() law: string;
  @ApiProperty() number: number;
}

export class Fact {
  @ApiProperty() question: string;
  @ApiProperty({ description: 'Empty: not known.' }) answer: string;
  @ApiProperty({ description: 'وصفك (from the description), إجابتك (answered), or empty.' }) source: string;
  @ApiProperty() why: string;
  @ApiProperty({ type: [LawRef] }) articles: LawRef[];
}

export class Deadline {
  @ApiProperty() law: string;
  @ApiProperty() number: number;
  @ApiProperty({ description: 'The clause of the article that sets the time limit.' }) clause: string;
}

export class Report {
  @ApiProperty() title: string;
  @ApiProperty({ type: Assessment }) assessment: Assessment;
  @ApiProperty() summary: string;
  @ApiProperty({ type: [LawPoint] }) law: LawPoint[];
  @ApiProperty({ type: [CourtPoint] }) courts: CourtPoint[];
  @ApiProperty({ type: [Calculation] }) calculations: Calculation[];
  @ApiProperty({ type: [UnknownFact] }) unknowns: UnknownFact[];
  @ApiProperty({ type: [Step] }) steps: Step[];
  @ApiProperty({ type: [String] }) strengths: string[];
  @ApiProperty({ type: [String] }) weaknesses: string[];
  @ApiProperty({ type: [String] }) documents: string[];
  @ApiProperty({ description: 'When and why to see a lawyer.' }) lawyer: string;
  @ApiPropertyOptional({ type: [Fact], description: "Mizan's paper only: what the ruling turns on." }) facts?: Fact[];
  @ApiPropertyOptional({ type: [Deadline], description: "Mizan's paper only: time limits." }) deadlines?: Deadline[];
}

// -- sources and lawyers ------------------------------------------------------------------------

export class SourceArticle {
  @ApiProperty() law: string;
  @ApiProperty() number: number;
  @ApiPropertyOptional({ type: String, nullable: true }) label?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) status?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) law_status?: string | null;
  @ApiProperty({ description: 'The official text.' }) text: string;
  @ApiPropertyOptional({ type: String, nullable: true, description: 'laws.moj.gov.sa' }) url?: string | null;

  @ApiProperty({
    enum: ['bank', 'question', 'judgment', 'search', 'procedure', 'learned'],
    description: "Why it is attached: the topic's articles, named in the question, cited by a ruling, found by search, " +
      'procedure of the area, or learned from lawyers\' papers.',
  })
  why: string;
}

export class SourceJudgment {
  @ApiProperty({ description: 'The number the paper uses for it, e.g. [1].' }) ref: number;
  @ApiProperty() id: string;
  @ApiProperty() title: string;
  @ApiPropertyOptional({ type: String, nullable: true }) category?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) court?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) city?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) date_hijri?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) citation?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) url?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) summary?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true, enum: ['for', 'partly', 'against', 'not_heard', 'settled'] })
  outcome?: string | null;
}

export class Sources {
  @ApiProperty({ type: [SourceArticle] }) articles: SourceArticle[];
  @ApiProperty({ type: [SourceJudgment] }) judgments: SourceJudgment[];
}

export class Lawyer {
  @ApiProperty() id: string;
  @ApiProperty() name: string;
  @ApiPropertyOptional() license_no?: string;
  @ApiPropertyOptional({ type: [String] }) specialties?: string[];
  @ApiPropertyOptional({ type: [String] }) cities?: string[];
  @ApiPropertyOptional() years_experience?: number;
  @ApiPropertyOptional() rating?: number;
  @ApiPropertyOptional() reviews?: number;
  @ApiPropertyOptional() price_from?: number;
  @ApiPropertyOptional({ type: [String] }) languages?: string[];
  @ApiPropertyOptional() bio?: string;
  @ApiPropertyOptional() booking_url?: string;
}

// -- routing (the switcher) ---------------------------------------------------------------------

export class RoutingSignals {
  @ApiProperty({ type: String, nullable: true, description: 'Question-bank topic, if any.' }) topic: string | null;
  @ApiProperty({ description: 'Close rulings in the library.' }) judgments: number;
  @ApiProperty({ description: 'Articles attached.' }) articles: number;
  @ApiProperty({ description: "Steps learned from lawyers' papers on the topic." }) learned_steps: number;
  @ApiProperty({ description: 'What the library lacks (law not loaded, no rulings in the area).' }) library_gaps: number;
  @ApiProperty({ description: 'The trained own model wrote the paper.' }) own_model: boolean;
}

export class Routing {
  @ApiProperty({ enum: ENGINE_IDS, description: 'The engine asked for.' }) mode: EngineId;
  @ApiProperty({ enum: ['mizan', 'claude'], description: 'The engine that wrote the paper.' }) chosen: 'mizan' | 'claude';

  @ApiProperty({
    enum: ROUTING_REASONS,
    description:
      'requested / upgrade: the engine named. covered: auto kept Mizan\'s paper (the library covers the case). ' +
      'own_model: the trained own model wrote it. not_covered: auto sent it to Claude (see missing). ' +
      "same_as_case: a follow-up, by the engine of the case's paper. claude_failed, claude_not_configured, " +
      "daily_budget_reached, user_daily_limit: auto wanted Claude but gave Mizan's paper.",
  })
  reason: RoutingReason;

  @ApiProperty({
    type: [String],
    enum: ['no_topic', 'few_judgments', 'few_articles', 'few_learned_steps', 'library_gap'],
    description: 'auto only: the coverage rules the case failed.',
  })
  missing: string[];

  @ApiProperty({ type: RoutingSignals, nullable: true, description: 'auto only: what the library holds for the case.' })
  signals: RoutingSignals | null;
}

// -- consultations ------------------------------------------------------------------------------

export class Paper {
  @ApiProperty({ description: '1, 2, ... in the consultation.' }) n: number;
  @ApiProperty({ enum: ['case', 'follow_up', 'upgrade'] }) purpose: 'case' | 'follow_up' | 'upgrade';
  @ApiProperty({ enum: ['mizan', 'claude'], description: 'The engine that wrote it.' }) engine: 'mizan' | 'claude';

  @ApiProperty({
    enum: ['library', 'own_model', 'claude'],
    description: "library: Mizan's library paper. own_model: Mizan's trained model. claude: Claude's analysis.",
  })
  kind: 'library' | 'own_model' | 'claude';

  @ApiProperty({ type: Routing }) routing: Routing;
  @ApiProperty({ type: Report }) report: Report;
  @ApiProperty({ description: 'The paper as RTL HTML, ready to show (style: GET /v1/paper.css).' }) html: string;
  @ApiProperty({ description: 'The suggested lawyers as HTML cards (empty when none).' }) lawyers_html: string;
  @ApiProperty({ type: Sources }) sources: Sources;
  @ApiProperty({ type: [Lawyer] }) lawyers: Lawyer[];
  @ApiProperty({ description: 'true until the platform adds its real lawyers (data/lawyers.json).' }) lawyers_are_examples: boolean;
  @ApiProperty() topic: string;
  @ApiProperty({ example: 'civil' }) area: string;
  @ApiProperty({ example: 'القضايا المدنية' }) area_label: string;
  @ApiProperty() city: string;
  @ApiProperty({ type: [String], description: 'What the library lacks for this case; show under the paper.' }) notes: string[];
  @ApiProperty({ description: 'What this paper cost in Claude usage (0 for Mizan\'s engine).' }) cost_usd: number;
  @ApiProperty({ example: '2026-12-22T11:29:00' }) created: string;
}

export class Question {
  @ApiProperty({ description: 'Send the answer under this index.' }) index: number;
  @ApiProperty() question: string;
  @ApiProperty({ description: 'Why it is asked; show it under the question.' }) why: string;
  @ApiProperty({ type: [String], description: 'Answer buttons; empty = free text.' }) options: string[];
}

export class Understood {
  @ApiProperty() question: string;
  @ApiProperty() answer: string;
}

export class ClaudeState {
  @ApiProperty({ description: 'This user can get a Claude paper now.' }) available: boolean;

  @ApiProperty({
    type: String,
    nullable: true,
    enum: ['claude_not_configured', 'daily_budget_reached', 'user_daily_limit'],
  })
  reason: string | null;

  @ApiProperty({ description: 'Claude papers left for this user today.' }) remaining_today: number;
}

export class ArticleLookupItem {
  @ApiProperty() law: string;
  @ApiProperty() number: number;
  @ApiPropertyOptional({ type: String, nullable: true }) status?: string | null;
  @ApiProperty() text: string;
  @ApiPropertyOptional({ type: String, nullable: true }) url?: string | null;
}

export class ArticleLookup {
  @ApiProperty({ description: 'The answer, as Markdown.' }) text: string;
  @ApiProperty({ type: [ArticleLookupItem] }) articles: ArticleLookupItem[];
}

export class Consultation {
  @ApiProperty({ example: 'c_3f2a9b1c0d4e5f6a7b8c' }) id: string;
  @ApiProperty({ enum: ENGINE_IDS, description: 'The engine asked for at the start.' }) engine: EngineId;

  @ApiProperty({
    enum: ['questions', 'answered', 'article'],
    description: 'questions: show `questions` and send the answers. answered: show the last paper. article: show `article`.',
  })
  status: 'questions' | 'answered' | 'article';

  @ApiProperty() created: string;
  @ApiProperty({ type: Number, nullable: true, description: '1 = first questions, 2+ = follow-up questions.' }) round: number | null;

  @ApiProperty({
    type: String,
    nullable: true,
    enum: ['bank', 'claude', 'standard'],
    description: "bank: Mizan's question bank (free). claude: written by Claude. standard: general questions.",
  })
  question_source: 'bank' | 'claude' | 'standard' | null;

  @ApiProperty() topic: string;
  @ApiProperty({ type: [Understood], description: 'Facts taken from the description (not asked again).' }) understood: Understood[];
  @ApiProperty({ type: [Question] }) questions: Question[];
  @ApiProperty({ type: [Paper], description: 'Every paper so far; the last is the current one.' }) papers: Paper[];
  @ApiProperty({ type: ArticleLookup, nullable: true, description: 'Answer to «ما نص المادة …؟».' }) article: ArticleLookup | null;
  @ApiProperty({ description: "Offer Claude's analysis of the case Mizan's engine answered (POST …/upgrade)." }) upgrade_available: boolean;
  @ApiProperty({ type: ClaudeState }) claude: ClaudeState;
}

// -- engines (the switcher) ---------------------------------------------------------------------

export class AutoRules {
  @ApiProperty() require_topic: boolean;
  @ApiProperty() min_judgments: number;
  @ApiProperty() min_articles: number;
  @ApiProperty() min_learned_steps: number;
  @ApiProperty() allow_library_gaps: boolean;
}

export class EngineChoice {
  @ApiProperty({ enum: ENGINE_IDS }) id: EngineId;
  @ApiProperty({ description: 'Arabic label for the switcher.' }) name: string;
  @ApiProperty({ description: 'Arabic, one sentence.' }) description: string;
  @ApiProperty({ enum: ['free', 'free_or_paid', 'paid'] }) cost: 'free' | 'free_or_paid' | 'paid';
  @ApiProperty({ description: 'Used when a request names no engine.' }) default: boolean;
  @ApiProperty({ description: 'Can be chosen now by this user.' }) available: boolean;
  @ApiProperty({ type: String, nullable: true }) reason: string | null;
  @ApiPropertyOptional({ description: 'claude only: Claude papers left for this user today.' }) remaining_today?: number;
  @ApiPropertyOptional({ description: "auto only: false = auto answers with Mizan's engine only for now." }) uses_claude?: boolean;
  @ApiPropertyOptional({ type: AutoRules, description: 'auto only: the coverage rules (engine settings MIZAN_AUTO_*).' })
  rules?: AutoRules;
}

export class EngineList {
  @ApiProperty({ enum: ENGINE_IDS }) default: EngineId;
  @ApiProperty({ type: [EngineChoice], description: 'In switcher order: mizan, auto, claude.' }) engines: EngineChoice[];
}

// -- library ------------------------------------------------------------------------------------

export class LawSummary {
  @ApiProperty() law: string;
  @ApiProperty({ description: 'Articles in the library.' }) articles: number;
  @ApiProperty({ type: String, nullable: true }) repealed_note: string | null;
}

export class LawList {
  @ApiProperty({ type: [LawSummary] }) laws: LawSummary[];
}

export class LawyerList {
  @ApiProperty({ type: [Lawyer] }) lawyers: Lawyer[];
  @ApiProperty({ description: 'true: example lawyers (the real list is not loaded yet).' }) examples: boolean;
}

export class SearchJudgment {
  @ApiProperty() id: string;
  @ApiProperty() title: string;
  @ApiPropertyOptional({ type: String, nullable: true }) category?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) court?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) date_hijri?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) citation?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) url?: string | null;
  @ApiPropertyOptional({ type: String, nullable: true }) summary?: string | null;
  @ApiProperty() score: number;
  @ApiPropertyOptional({ type: String, nullable: true }) outcome?: string | null;
}

export class SearchArticle {
  @ApiProperty() law: string;
  @ApiProperty() number: number;
  @ApiPropertyOptional({ type: String, nullable: true }) status?: string | null;
  @ApiProperty() text: string;
  @ApiPropertyOptional({ type: String, nullable: true }) url?: string | null;
  @ApiProperty() score: number;
}

export class SearchResult {
  @ApiPropertyOptional({ type: [SearchJudgment] }) judgments?: SearchJudgment[];
  @ApiPropertyOptional({ type: [SearchArticle] }) articles?: SearchArticle[];
}

// -- health -------------------------------------------------------------------------------------

export class EngineHealth {
  @ApiProperty() ok: boolean;
  @ApiProperty({ type: 'object', additionalProperties: true, description: 'mizan, claude and auto: available, model, rules.' })
  engines: Record<string, unknown>;

  @ApiProperty({ enum: ENGINE_IDS }) default_engine: EngineId;
  @ApiProperty({ type: 'object', additionalProperties: true, example: { laws: 7, articles: 1644, judgments: 119, topics: 22 } })
  library: Record<string, number>;

  @ApiProperty({ type: 'object', additionalProperties: true, example: { count: 6, examples: true } })
  lawyers: Record<string, unknown>;
}

export class ApiInfo {
  @ApiProperty({ example: 'mizan-api' }) name: string;
  @ApiProperty({ example: '1.0.0' }) version: string;
}

export class Health {
  @ApiProperty({ description: 'false when the engine cannot be reached (status 503).' }) ok: boolean;
  @ApiProperty({ type: ApiInfo }) api: ApiInfo;
  @ApiProperty({ type: EngineHealth, nullable: true }) engine: EngineHealth | null;
  @ApiPropertyOptional({ type: ErrorDetail }) error?: ErrorDetail;
}

/** One server-sent event of a streamed call (see docs/streaming.md). */
export interface MizanEvent {
  event: 'progress' | 'partial' | 'paper' | 'done' | 'error';
  data: any;
}
