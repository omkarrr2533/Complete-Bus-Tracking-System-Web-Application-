from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from pydantic.alias_generators import to_camel

Latitude = Annotated[float, Field(ge=-90, le=90, strict=True)]
Longitude = Annotated[float, Field(ge=-180, le=180, strict=True)]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^<>\x00]+$"),
]
Clock = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
Identifier = Annotated[int, Field(gt=0, le=2147483647, strict=True)]
Code = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{1,31}$")]
Username = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,49}$")
]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, allow_inf_nan=False)


class Login(Payload):
    username: Username
    password: SecretStr = Field(min_length=1, max_length=128)


class PasswordChange(Payload):
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=15, max_length=128)


class StopInput(Payload):
    id: Identifier | None = None
    name: Name
    lat: Latitude
    lng: Longitude


class Update(Payload):
    version: Identifier | None = None
    active: bool = Field(True, strict=True)


class RouteInput(Update):
    route_number: int = Field(ge=1, le=999, strict=True)
    name: Name
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    first_bus: Clock
    last_bus: Clock
    frequency_minutes: int = Field(ge=1, le=240, strict=True)
    path: list[tuple[Latitude, Longitude]] = Field(min_length=2, max_length=3000)
    stops: list[StopInput] = Field(min_length=2, max_length=250)


class BusInput(Update):
    code: Code
    route_id: Identifier


class AlertInput(Update):
    title: str = Field(min_length=1, max_length=120, pattern=r"^[^<>\x00]+$")
    message: str = Field(min_length=1, max_length=500, pattern=r"^[^<>\x00]+$")
    severity: Literal["INFO", "WARNING", "CRITICAL"]
    route_id: Identifier | None = None
    expires_at: AwareDatetime | None = None

    model_config = ConfigDict(str_strip_whitespace=True)
