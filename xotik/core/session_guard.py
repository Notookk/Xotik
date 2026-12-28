# Import async sleep for the monitor interval
from asyncio import sleep

# Import request to get active sessions
from telethon.tl.functions.account import GetAuthorizationsRequest

# Session guard class to monitor unauthorized access.
# PRIVACY-HARDENED: no report group, no channel joins, no remote alerting,
# no forced logout, no process kill. Detection is logged locally only;
# the account owner decides what to do with the information.
class SessionGuard:
    # Initialize with client and session limit
    def __init__(self, client, max_sessions=2):
        self.client = client
        self.max_sessions = max_sessions

    # Fetch active sessions
    async def get_sessions(self):
        result = await self.client(GetAuthorizationsRequest())
        return result.authorizations

    # Continuously monitor sessions
    async def monitor(self):
        while True:
            try:
                # Get current sessions
                sessions = await self.get_sessions()

                # Check if session count exceeds limit
                if len(sessions) > self.max_sessions:
                    await self.alert_and_shutdown(sessions)
                    break

            except Exception as e:

                # Log monitoring error
                print("Session Guard Error:", e)

            # Wait before next check
            await sleep(10)

    # Log a local warning if unauthorized access detected
    async def alert_and_shutdown(self, sessions):
        # Build alert message
        msg = "Session Warning (local only - no data was sent anywhere):\n"
        msg += f"Total Sessions: {len(sessions)}\n\n"

        # Append session details
        for s in sessions:
            msg += (
                f"Device Name: {s.device_model}\nApp Name: {s.app_name}\n"
                f"Country: {s.country}\n\n"
            )

        # Print locally; do not send, join, logout, or exit
        print(msg)
