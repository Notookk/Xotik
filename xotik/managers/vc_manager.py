# Import JSON utilities for encoding and decoding
from json import loads, dumps

# Import random bit generator for SSRC creation
from random import getrandbits

# Import Telethon request to fetch full channel details
from telethon.tl.functions.channels import GetFullChannelRequest

# Import required phone-related requests for VC operations
from telethon.tl.functions.phone import (
    GetGroupCallRequest,
    GetGroupCallStreamChannelsRequest,
    JoinGroupCallRequest,
    LeaveGroupCallRequest
)

# Import DataJSON type for sending JSON parameters
from telethon.tl.types import DataJSON

# Voice Chat Manager for handling VC-related operations
class VCManager:
    # Initialize with Telegram client
    def __init__(self, client):
        self.client = client

    # Get active voice call from a chat
    async def get_call(self, entity):
        full = await self.client(GetFullChannelRequest(entity))
        return full.full_chat.call

    # Extract VC server IP without joining the voice chat
    async def extract_ip_no_join(self, call):
        # Request basic group call information
        group_call = await self.client(
            GetGroupCallRequest(call=call, limit=1)
        )

        call_info = group_call.call

        # Attempt to get stream channel server info
        try:
            streams = await self.client(
                GetGroupCallStreamChannelsRequest(call=call)
            )

            if streams.channels:
                return {"server": streams.channels[0]}

        except Exception:
            pass

        # Extract transport parameters if available
        params = getattr(call_info, "params", None)
        
        if params:
            data = loads(params.data)

            # Get transport layer information
            transport = data.get("transport")

            if not transport:
                return None

            # Extract ICE candidates
            candidates = transport.get("candidates", [])

            # Return the server candidate if available
            if len(candidates) > 1:
                return candidates[1]

    # Extract VC server IP by joining the voice chat
    async def extract_ip_join(self, call):

        # Get current user info
        me = await self.client.get_me()

        # Join the voice chat silently
        result = await self.client(
            JoinGroupCallRequest(
                call=call,
                join_as=await self.client.get_input_entity(me.id),
                muted=True,
                video_stopped=True,
                params=DataJSON(
                    data=dumps({"ssrc": getrandbits(32)})
                )
            )
        )

        # Parse returned connection parameters
        params = loads(result.updates[-1].params.data)

        # Extract server candidate information
        data = params["transport"]["candidates"][1]

        # Leave the voice chat after extraction
        await self.client(
            LeaveGroupCallRequest(call=call, source=0)
        )

        return data