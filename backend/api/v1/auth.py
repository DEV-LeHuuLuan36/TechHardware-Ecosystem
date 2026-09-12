from fastapi import APIRouter, HTTPException, status, Depends
from datetime import datetime
from core.database import get_database
from core.security import verify_password, get_password_hash, create_access_token, get_current_user
from schemas import UserCreate, UserLogin, UserResponse, Token

router = APIRouter(prefix="/auth", tags=["auth"])

@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(user_in: UserCreate):
    db = get_database()
    existing = await db["users"].find_one({
        "$or": [{"username": user_in.username}, {"email": user_in.email}]
    })
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already registered"
        )
    user_dict = {
        "username": user_in.username,
        "email": user_in.email,
        "full_name": user_in.full_name or user_in.username,
        "hashed_password": get_password_hash(user_in.password),
        "role": user_in.role or "customer",
        "is_admin": user_in.role == "admin",
        "is_active": True,
        "created_at": datetime.utcnow()
    }
    res = await db["users"].insert_one(user_dict)
    user_dict["id"] = str(res.inserted_id)
    return UserResponse(**user_dict)

@router.post("/login", response_model=Token)
async def login(credentials: UserLogin):
    db = get_database()
    user = await db["users"].find_one({
        "$or": [{"username": credentials.username}, {"email": credentials.username}]
    })
    if not user or not verify_password(credentials.password, user.get("hashed_password", "")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username/email or password"
        )
    if not user.get("is_active", True):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Account is deactivated")
        
    user["id"] = str(user["_id"])
    token = create_access_token({"sub": user["username"], "role": user.get("role", "customer")})
    return Token(
        access_token=token,
        token_type="bearer",
        user=UserResponse(**user)
    )

@router.get("/me", response_model=UserResponse)
async def get_me(current_user: dict = Depends(get_current_user)):
    return UserResponse(**current_user)
