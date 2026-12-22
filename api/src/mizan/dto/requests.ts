/** What the API accepts. Validated before anything reaches the engine; unknown fields are dropped. */
import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import { Type } from 'class-transformer';
import { IsBoolean, IsIn, IsInt, IsOptional, IsString, Max, MaxLength, Min, MinLength, ValidateBy } from 'class-validator';
import type { ValidationOptions } from 'class-validator';
import { ENGINE_IDS } from './responses';
import type { EngineId } from './responses';

export const MAX_TEXT = 4000;
const MAX_QUESTIONS = 30;

const ENGINE_DOC =
  'mizan: Mizan\'s own engine (free). claude: Claude\'s full analysis (paid, limited per user per day). ' +
  "auto: Mizan's engine first; Claude only when Mizan's library does not cover the case.";

/** answers: a list in question order, or an object keyed by question index ("0", "1", ...). */
export function isAnswers(value: unknown): boolean {
  const text = (x: unknown) => typeof x === 'string' && x.length <= MAX_TEXT;
  if (Array.isArray(value)) {
    return value.length <= MAX_QUESTIONS && value.every(text);
  }
  if (value !== null && typeof value === 'object') {
    const entries = Object.entries(value);
    return entries.length <= MAX_QUESTIONS && entries.every(([k, v]) => /^\d{1,2}$/.test(k) && text(v));
  }
  return false;
}

function IsAnswers(options?: ValidationOptions) {
  return ValidateBy(
    {
      name: 'isAnswers',
      validator: {
        validate: isAnswers,
        defaultMessage: () =>
          `answers must be a list of strings, or an object of strings keyed by question index (each at most ${MAX_TEXT} characters)`,
      },
    },
    options,
  );
}

export class CreateConsultationDto {
  @ApiProperty({
    description: "The person's description of the problem, in their own words (Arabic).",
    maxLength: MAX_TEXT,
    example: 'اشتريت سيارة مستعملة من معرض قبل أسبوعين وظهر فيها عيب في القير والمعرض رفض يرجعها',
  })
  @IsString()
  @MinLength(1)
  @MaxLength(MAX_TEXT)
  description: string;

  @ApiPropertyOptional({ enum: ENGINE_IDS, description: `${ENGINE_DOC} Default: the engine's MIZAN_DEFAULT_ENGINE (mizan).` })
  @IsOptional()
  @IsIn(ENGINE_IDS)
  engine?: EngineId;
}

export class AnswerDto {
  @ApiPropertyOptional({
    oneOf: [
      { type: 'array', items: { type: 'string' } },
      { type: 'object', additionalProperties: { type: 'string' } },
    ],
    description:
      'A list in question order, or an object keyed by question index. An empty answer means "not known". ' +
      'Questions left out are taken as not known.',
    example: ['نعم', 'قبل أسبوعين', ''],
  })
  @IsOptional()
  @IsAnswers()
  answers?: string[] | Record<string, string>;

  @ApiPropertyOptional({ description: 'Anything else the person wants to add.', maxLength: MAX_TEXT })
  @IsOptional()
  @IsString()
  @MaxLength(MAX_TEXT)
  extra?: string;

  @ApiPropertyOptional({ description: "The person's city (helps suggest a lawyer).", maxLength: 80, example: 'جدة' })
  @IsOptional()
  @IsString()
  @MaxLength(80)
  city?: string;

  @ApiPropertyOptional({ description: 'true: skip the questions and write the paper with what is known.' })
  @IsOptional()
  @IsBoolean()
  skip?: boolean;

  @ApiPropertyOptional({ enum: ENGINE_IDS, description: `Switch engine for this paper (default: the consultation's). ${ENGINE_DOC}` })
  @IsOptional()
  @IsIn(ENGINE_IDS)
  engine?: EngineId;
}

export class MessageDto {
  @ApiProperty({
    description: 'A follow-up question about the same case. While questions are pending, it is taken as more details.',
    maxLength: MAX_TEXT,
    example: 'وهل يحق لي طلب تعويض عن مدة التعطل؟',
  })
  @IsString()
  @MinLength(1)
  @MaxLength(MAX_TEXT)
  text: string;

  @ApiPropertyOptional({ enum: ENGINE_IDS, description: `Switch engine for this answer. ${ENGINE_DOC}` })
  @IsOptional()
  @IsIn(ENGINE_IDS)
  engine?: EngineId;
}

export class SearchQueryDto {
  @ApiProperty({ description: 'Words to search for.', maxLength: 300, example: 'عيب خفي في سيارة' })
  @IsString()
  @MinLength(1)
  @MaxLength(300)
  q: string;

  @ApiPropertyOptional({ enum: ['all', 'judgments', 'articles'], default: 'all' })
  @IsOptional()
  @IsIn(['all', 'judgments', 'articles'])
  kind?: 'all' | 'judgments' | 'articles';

  @ApiPropertyOptional({ minimum: 1, maximum: 30, default: 10, description: 'Results per kind.' })
  @IsOptional()
  @Type(() => Number)
  @IsInt()
  @Min(1)
  @Max(30)
  k?: number;
}

export const AREAS = [
  'administrative',
  'arbitration',
  'civil',
  'commercial',
  'companies',
  'criminal',
  'enforcement',
  'labor',
  'personal_status',
  'real_estate',
  'traffic',
] as const;

export class LawyersQueryDto {
  @ApiPropertyOptional({ enum: AREAS, description: "Practice area (a paper's `area`)." })
  @IsOptional()
  @IsIn(AREAS)
  area?: string;

  @ApiPropertyOptional({ maxLength: 80, example: 'الرياض' })
  @IsOptional()
  @IsString()
  @MaxLength(80)
  city?: string;
}

export class PaperQueryDto {
  @ApiPropertyOptional({ description: 'Paper number (1, 2, ...); default: the last.' })
  @IsOptional()
  @Type(() => Number)
  @IsInt()
  @Min(1)
  n?: number;
}
