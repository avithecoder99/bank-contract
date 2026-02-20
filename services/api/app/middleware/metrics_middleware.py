import time
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.db.pg import get_conn, put_conn


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        response: Response | None = None

        try:
            response = await call_next(request)
            return response
        finally:
            path = request.url.path

            # Skip writing metrics for metrics endpoints (but DO NOT return)
            if path.startswith("/api/metrics"):
                pass
            else:
                latency_ms = int((time.perf_counter() - start) * 1000)
                method = request.method
                client_ip = request.client.host if request.client else None
                status_code = response.status_code if response is not None else 500

                conn = None
                try:
                    conn = get_conn()
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO api_request_metrics (method, path, status_code, latency_ms, client_ip)
                            VALUES (%s, %s, %s, %s, %s)
                            """,
                            (method, path, status_code, latency_ms, client_ip),
                        )
                    conn.commit()
                except Exception:
                    if conn:
                        try:
                            conn.rollback()
                        except Exception:
                            pass
                finally:
                    if conn:
                        put_conn(conn)
