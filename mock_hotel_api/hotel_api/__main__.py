"""Start the service with `python -m hotel_api`, using HOST, PORT and LOG_LEVEL from the environment."""

import uvicorn

from hotel_api.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run("hotel_api.main:app", host=settings.host, port=settings.port, log_level=settings.log_level)


if __name__ == "__main__":
    main()
