"""Pydantic v2 schemas for CampusMeet REST API."""
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator


class ProblemDetails(BaseModel):
    status: int
    code: str
    message: str
    details: Optional[Dict[str, Any]] = None


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str = "1.1.0-lab8"
    database: str = "connected"
    timestamp: str


class TokenRequest(BaseModel):
    username: Optional[str] = None
    password: Optional[str] = None
    role: Optional[str] = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    user_id: str
    role: str
    full_name: str


class VenueResponse(BaseModel):
    id: str
    name: str
    address: str
    latitude: float
    longitude: float
    total_capacity: int


class EventBase(BaseModel):
    title: str
    slug: str
    event_type: str = Field(default="meetup", description="meetup | hackathon | workshop")
    status: str = Field(default="registration_open", description="draft | registration_open | closed | completed")
    venue_id: str
    start_time: str
    end_time: str
    capacity_limit: int = Field(ge=1)
    waitlist_enabled: bool = True


class EventCreate(EventBase):
    pass


class EventResponse(EventBase):
    id: str
    organizer_user_id: str
    free_spots: int
    waitlist_enabled: bool
    version: int


class EventListResponse(BaseModel):
    items: List[EventResponse]
    total: int
    page: int
    limit: int


class RegistrationRequest(BaseModel):
    join_waitlist: bool = True


class TicketResponse(BaseModel):
    id: str
    ticket_code: str
    event_id: str
    user_id: str
    status: str = Field(description="registered | waitlisted | checked_in | cancelled")
    created_at: str
    qr_payload: Optional[str] = None
    hmac_token: Optional[str] = None


class TicketListResponse(BaseModel):
    items: List[TicketResponse]
    total: int


class CheckInRequest(BaseModel):
    client_scan_id: str
    scanned_payload: Optional[str] = None
    payload: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def resolve_payload(cls, data: Any) -> Any:
        if isinstance(data, dict):
            p = data.get("scanned_payload") or data.get("payload")
            if not p:
                raise ValueError("Field 'scanned_payload' or 'payload' is required and cannot be empty")
            data["scanned_payload"] = p
            data["payload"] = p
        return data


class CheckInResponse(BaseModel):
    id: str
    event_id: str
    ticket_id: str
    scanned_by_volunteer_id: str
    client_scan_id: str
    verdict: str
    verification_mode: str = "online"
    scanned_at: str


# ==========================================================================
# Lab 8: accounts, sessions, rich catalogue, schedule, statistics, assistant
# ==========================================================================
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$"


class RegisterRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=150)

    @model_validator(mode="after")
    def password_strength(self):
        if not any(c.isdigit() for c in self.password) or not any(c.isalpha() for c in self.password):
            raise ValueError("Пароль должен содержать буквы и цифры")
        if not self.full_name.strip():
            raise ValueError("Имя не может быть пустым")
        return self


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class PublicUser(BaseModel):
    id: str
    email: str
    full_name: str
    role: str
    created_at: Optional[str] = None


class AuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int
    session_id: str
    user: PublicUser


class ProfileResponse(PublicUser):
    tickets_total: int = 0
    tickets_active: int = 0
    favourites: int = 0


class ProfileUpdate(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class SessionResponse(BaseModel):
    id: str
    user_agent: str
    created_at: str
    last_used_at: str
    expires_at: str
    current: bool


EVENT_TYPES = r"^(meetup|hackathon|workshop|lecture|networking)$"
EVENT_STATUSES = r"^(draft|published|registration_open|registration_closed|ongoing|completed|cancelled)$"


class EventInput(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    slug: str = Field(min_length=3, max_length=120, pattern=r"^[a-z0-9-]+$")
    event_type: str = Field(pattern=EVENT_TYPES)
    status: str = Field(default="draft", pattern=EVENT_STATUSES)
    venue_id: str = Field(min_length=1, max_length=36)
    start_time: str
    end_time: str
    capacity_limit: int = Field(ge=1, le=5000)
    waitlist_enabled: bool = True
    description: str = Field(default="", max_length=4000)
    tags: List[str] = Field(default_factory=list, max_length=10)
    cover: str = Field(default="", max_length=40, pattern=r"^[a-z-]*$")


class MyTicketRef(BaseModel):
    id: str
    status: str


class EventDetails(EventResponse):
    description: str = ""
    tags: List[str] = []
    cover: str = ""
    venue_name: str = ""
    venue_address: str = ""
    registered_count: int = 0
    waitlist_count: int = 0
    checked_in_count: int = 0
    my_ticket: Optional[MyTicketRef] = None
    can_manage: bool = False


class EventDetailsList(BaseModel):
    items: List[EventDetails]
    total: int
    page: int
    limit: int


class TicketDetails(TicketResponse):
    event_title: str
    event_start_time: str
    event_end_time: str
    event_cover: str = ""
    venue_name: str
    waitlist_position: Optional[int] = None


class TicketDetailsList(BaseModel):
    items: List[TicketDetails]
    total: int


class ScheduleItemInput(BaseModel):
    id: Optional[str] = Field(default=None, max_length=36, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=2, max_length=200)
    room: str = Field(min_length=1, max_length=100)
    start_time: str
    end_time: str
    speaker_user_id: Optional[str] = None


class ScheduleReplace(BaseModel):
    items: List[ScheduleItemInput] = Field(max_length=100)


class ScheduleItem(BaseModel):
    id: str
    event_id: str
    title: str
    room: str
    start_time: str
    end_time: str
    speaker_user_id: Optional[str] = None
    speaker_name: Optional[str] = None
    in_my_schedule: bool = False


class MyScheduleItem(BaseModel):
    id: str
    event_id: str
    event_title: str
    title: str
    room: str
    start_time: str
    end_time: str
    speaker_name: Optional[str] = None
    conflicts_with: List[str] = []


class MyScheduleReplace(BaseModel):
    schedule_item_ids: List[str] = Field(max_length=200)


class EventStats(BaseModel):
    event_id: str
    capacity_limit: int
    registered: int
    checked_in: int
    waitlisted: int
    cancelled: int
    free_spots: int
    fill_rate: float
    scans: Dict[str, int]
    checkins_by_hour: List[Dict[str, Any]]


class Attendee(BaseModel):
    id: str
    ticket_code: str
    status: str
    created_at: str
    full_name: str
    email: str


class ScanInput(BaseModel):
    client_scan_id: str = Field(min_length=1, max_length=80)
    scanned_payload: str = Field(min_length=1, max_length=4096)


class CheckInBatch(BaseModel):
    device_id: str = Field(min_length=1, max_length=80)
    scans: List[ScanInput] = Field(max_length=500)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)


class ChatResponse(BaseModel):
    reply: str
    intent: str
    items: List[Dict[str, Any]] = []
    suggestions: List[str] = []
    tool: Optional[str] = None
