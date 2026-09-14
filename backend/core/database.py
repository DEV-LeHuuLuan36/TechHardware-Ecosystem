from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from core.config import settings
import logging

logger = logging.getLogger("uvicorn.error")

class Database:
    client: AsyncIOMotorClient = None
    db: AsyncIOMotorDatabase = None

db_instance = Database()

async def connect_to_mongo():
    uri = settings.EFFECTIVE_MONGODB_URI
    logger.info(f"Connecting to MongoDB at {uri}...")
    db_instance.client = AsyncIOMotorClient(
        uri,
        maxPoolSize=50,
        minPoolSize=10,
        serverSelectionTimeoutMS=5000
    )
    db_instance.db = db_instance.client[settings.MONGODB_DATABASE]
    
    # Initialize indexes
    try:
        # Users indexes
        await db_instance.db["users"].create_index("username", unique=True)
        await db_instance.db["users"].create_index("email", unique=True)
        
        # Products indexes
        await db_instance.db["products"].create_index("slug", unique=True)
        await db_instance.db["products"].create_index("category_id")
        await db_instance.db["products"].create_index([("name", "text"), ("description", "text"), ("brand", "text")])
        
        # Categories indexes
        await db_instance.db["categories"].create_index("slug", unique=True)
        
        # Compatibility rules index
        await db_instance.db["compatibility_rules"].create_index("rule_key", unique=True)
        
        # Orders index
        await db_instance.db["orders"].create_index("user_id")
        await db_instance.db["orders"].create_index("created_at")
        
        logger.info(f"MongoDB connected and indexes verified on '{settings.MONGODB_DATABASE}'!")
    except Exception as e:
        logger.warning(f"Index creation warning: {e}")

async def close_mongo_connection():
    logger.info("Closing MongoDB connection...")
    if db_instance.client:
        db_instance.client.close()
        logger.info("MongoDB connection closed.")

def get_database() -> AsyncIOMotorDatabase:
    return db_instance.db
