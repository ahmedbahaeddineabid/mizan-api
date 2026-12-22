import { HttpException } from '@nestjs/common';

/**
 * An error in the API's one error format: {"error": {"code", "message"}}.
 * `code` is stable (branch on it); `message` is Arabic and can be shown to the user.
 */
export class MizanApiError extends HttpException {
  constructor(
    status: number,
    readonly code: string,
    message: string,
    details?: string[],
  ) {
    super({ error: { code, message, ...(details?.length ? { details } : {}) } }, status);
  }
}

export const MESSAGES = {
  unauthorized: 'مفتاح API مفقود أو غير صحيح.',
  notFound: 'لا توجد استشارة بهذا الرقم، أو انتهت مدتها.',
  engineUnavailable: 'خدمة ميزان غير متاحة الآن؛ حاول بعد قليل.',
  engineTimeout: 'تأخرت خدمة ميزان في الرد؛ حاول مرة أخرى.',
  internal: 'حدث خطأ داخلي.',
} as const;
