export class ServiceError extends Error {
  constructor(statusCode, detail) {
    const message = Array.isArray(detail)
      ? detail.map((item) => item?.msg || String(item)).join('; ')
      : String(detail);
    super(message);
    this.name = 'ServiceError';
    this.statusCode = statusCode;
    this.detail = detail;
  }
}
