#!/bin/bash

# Default PUID/PGID to 1000 when not explicitly set.
export PUID=${PUID:-1000}
export PGID=${PGID:-1000}

# Validate PUID/PGID are positive integers before any user/group operations.
# Non-numeric values would cause useradd/groupadd to fail with confusing errors.
if ! [[ "$PUID" =~ ^[0-9]+$ ]] || ! [[ "$PGID" =~ ^[0-9]+$ ]]; then
    echo ""
    echo "================================================================"
    echo "ERROR: PUID and PGID must be positive integers."
    echo "  PUID=$PUID  PGID=$PGID"
    echo "  Please set valid numeric values (default: 1000)."
    echo "================================================================"
    echo ""
    exit 1
fi

# Block UID/GID 0 to prevent renaming the root user/group.
if [ "$PUID" = "0" ] || [ "$PGID" = "0" ]; then
    echo ""
    echo "================================================================"
    echo "ERROR: PUID=0 or PGID=0 is not supported."
    echo "  Please set PUID and PGID to a non-zero value (default: 1000)."
    echo "================================================================"
    echo ""
    exit 1
fi

# Check if group with PGID exists
if getent group "$PGID" >/dev/null 2>&1; then
    # Group exists, check if it's named correctly (should match DISPATCHARR_USER)
    existing_group=$(getent group "$PGID" | cut -d: -f1)
    if [ "$existing_group" != "$DISPATCHARR_USER" ]; then
        # Rename the existing group to match DISPATCHARR_USER
        groupmod -n "$DISPATCHARR_USER" "$existing_group"
        echo "Group $existing_group with GID $PGID renamed to $DISPATCHARR_USER"
    fi
else
    # Group doesn't exist, create it with same name as DISPATCHARR_USER
    groupadd -g "$PGID" "$DISPATCHARR_USER"
    echo "Group $DISPATCHARR_USER with GID $PGID created"
fi

# Create user if it doesn't exist
if ! getent passwd "$PUID" > /dev/null 2>&1; then
    useradd -u "$PUID" -g "$PGID" -m "$DISPATCHARR_USER"
else
    existing_user=$(getent passwd "$PUID" | cut -d: -f1)
    if [ "$existing_user" != "$DISPATCHARR_USER" ]; then
        usermod -l "$DISPATCHARR_USER" -g "$PGID" "$existing_user"
    fi
fi

# Get the GID of /dev/dri/renderD128 on the host (must be mounted into container)
if [ -e "/dev/dri/renderD128" ]; then
    HOST_RENDER_GID=$(stat -c '%g' /dev/dri/renderD128)

    # Check if this GID belongs to the video group
    VIDEO_GID=$(getent group video 2>/dev/null | cut -d: -f3)

    if [ "$HOST_RENDER_GID" = "$VIDEO_GID" ]; then
        echo "RenderD128 GID ($HOST_RENDER_GID) matches video group GID. Using video group for GPU access."
        # Make sure DISPATCHARR_USER is in video group
        if ! id -nG "$DISPATCHARR_USER" | grep -qw "video"; then
            usermod -a -G video "$DISPATCHARR_USER"
            echo "Added user $DISPATCHARR_USER to video group for GPU access"
        fi
    else
        # We need to ensure render group exists with correct GID
        if getent group render >/dev/null; then
            CURRENT_RENDER_GID=$(getent group render | cut -d: -f3)
            if [ "$CURRENT_RENDER_GID" != "$HOST_RENDER_GID" ]; then
                # Check if another group already has the target GID
                if getent group "$HOST_RENDER_GID" >/dev/null 2>&1; then
                    EXISTING_GROUP=$(getent group "$HOST_RENDER_GID" | cut -d: -f1)
                    echo "Warning: Cannot change render group GID to $HOST_RENDER_GID as it's already used by group '$EXISTING_GROUP'"
                    # Add user to the existing group with the target GID to ensure device access
                    if ! id -nG "$DISPATCHARR_USER" | grep -qw "$EXISTING_GROUP"; then
                        usermod -a -G "$EXISTING_GROUP" "$DISPATCHARR_USER" || echo "Warning: Failed to add user to $EXISTING_GROUP group"
                        echo "Added user $DISPATCHARR_USER to $EXISTING_GROUP group for GPU access"
                    fi
                else
                    echo "Changing render group GID from $CURRENT_RENDER_GID to $HOST_RENDER_GID"
                    groupmod -g "$HOST_RENDER_GID" render || echo "Warning: Failed to change render group GID. Continuing anyway..."
                fi
            fi
        else
            echo "Creating render group with GID $HOST_RENDER_GID"
            groupadd -g "$HOST_RENDER_GID" render
        fi

        # Make sure DISPATCHARR_USER is in render group
        if ! id -nG "$DISPATCHARR_USER" | grep -qw "render"; then
            usermod -a -G render "$DISPATCHARR_USER"
            echo "Added user $DISPATCHARR_USER to render group for GPU access"
        fi
    fi
else
    echo "ℹ️ /dev/dri/renderD128 not found. GPU acceleration may not be available."
fi

# Always add user to video group for hardware acceleration if it exists
# (some systems use video group for general GPU access)
if getent group video >/dev/null 2>&1; then
    if ! id -nG "$DISPATCHARR_USER" | grep -qw "video"; then
        usermod -a -G video "$DISPATCHARR_USER"
        echo "Added user $DISPATCHARR_USER to video group for hardware acceleration access"
    fi
fi

# Run nginx as specified user (replace any existing user directive on line 1)
sed -i "1s/^user .*/user $DISPATCHARR_USER;/" /etc/nginx/nginx.conf
