import type { ContentfulStatusCode } from "hono/utils/http-status";

/**
 * Every error the API returns has the same shape so agents can branch on `code`:
 *   { "error": { "code": "payment_required", "message": "...", ...details } }
 */
export class ApiError extends Error {
  constructor(
    public status: ContentfulStatusCode,
    public code: string,
    message: string,
    public details: Record<string, unknown> = {},
  ) {
    super(message);
  }
  toJSON() {
    return { error: { code: this.code, message: this.message, ...this.details } };
  }
}

export const notFound = (what: string) => new ApiError(404, "not_found", `${what} not found`);
export const badRequest = (message: string, details?: Record<string, unknown>) =>
  new ApiError(400, "invalid_request", message, details);
export const forbidden = (message: string) => new ApiError(403, "forbidden", message);
