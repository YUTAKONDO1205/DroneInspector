function [state, out] = queueStep(state, eventId, enqueue, ackReceived, ackTimeout, linkAvailable, config)
%QUEUESTEP Deterministic bounded FIFO with explicit ACK priority.
%   ACK is processed before a simultaneous timeout and before enqueue.  A
%   full queue never overwrites old evidence; overflow is surfaced while the
%   local record remains retained by policyStep.

arguments
    state = []
    eventId (1,1) uint64 = uint64(0)
    enqueue (1,1) logical = false
    ackReceived (1,1) logical = false
    ackTimeout (1,1) logical = false
    linkAvailable (1,1) logical = true
    config (1,1) struct = struct()
end

cfg = normalizeConfig(config);
state = normalizeState(state);
out = struct("transition", "IDLE", "ackProcessed", false, ...
    "timeoutProcessed", false, "timeoutIgnoredByAck", false, ...
    "enqueued", false, "overflow", false, "dequeuedId", uint64(0), ...
    "headId", uint64(0), "queueLen", uint16(numel(state.items)), ...
    "retry", state.retry, "sendReady", false);

% Highest priority: an ACK always wins over a timeout in the same step.
if ackReceived && ~isempty(state.items)
    out.dequeuedId = state.items(1);
    state.items(1) = [];
    state.retry = uint16(0);
    state.sentCount = satInc32(state.sentCount);
    out.ackProcessed = true;
    out.timeoutIgnoredByAck = ackTimeout;
    out.transition = "ACK_DEQUEUE";
elseif ackTimeout && ~isempty(state.items)
    state.retry = satInc16(state.retry, cfg.AMax);
    out.timeoutProcessed = true;
    if state.retry >= cfg.AMax
        out.transition = "TIMEOUT_RETAIN";
    else
        out.transition = "TIMEOUT_RETRY";
    end
end

% Enqueue happens after dequeue, so an ACK can free one slot this step.
if enqueue
    if numel(state.items) < double(cfg.QMax)
        state.items(end + 1) = eventId;
        state.enqueuedCount = satInc32(state.enqueuedCount);
        out.enqueued = true;
        if out.transition == "IDLE"
            out.transition = "ENQUEUE";
        else
            out.transition = out.transition + "_AND_ENQUEUE";
        end
    else
        state.overflowCount = satInc32(state.overflowCount);
        out.overflow = true;
        if out.transition == "IDLE"
            out.transition = "QUEUE_OVERFLOW";
        else
            out.transition = out.transition + "_OVERFLOW";
        end
    end
end

out.queueLen = uint16(numel(state.items));
out.retry = state.retry;
out.sendReady = linkAvailable && ~isempty(state.items);
if ~isempty(state.items)
    out.headId = state.items(1);
end
end

function cfg = normalizeConfig(cfg)
if ~isfield(cfg, "QMax"), cfg.QMax = uint16(16); end
if ~isfield(cfg, "AMax"), cfg.AMax = uint16(3); end
cfg.QMax = uint16(cfg.QMax);
cfg.AMax = uint16(cfg.AMax);
if cfg.QMax == 0 || cfg.AMax == 0
    error("isr:queueStep:InvalidLimit", "QMax and AMax must be positive.");
end
end

function state = normalizeState(state)
if isempty(state)
    state = struct("items", uint64.empty(1,0), "retry", uint16(0), ...
        "overflowCount", uint32(0), "enqueuedCount", uint32(0), ...
        "sentCount", uint32(0));
end
end

function value = satInc16(value, limit)
if value < limit
    value = value + uint16(1);
end
end

function value = satInc32(value)
if value < intmax("uint32")
    value = value + uint32(1);
end
end
