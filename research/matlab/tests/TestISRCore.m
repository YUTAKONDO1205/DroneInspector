classdef TestISRCore < matlab.unittest.TestCase
    methods (TestClassSetup)
        function addProjectPath(~)
            testsDir = fileparts(mfilename("fullpath"));
            addpath(fileparts(testsDir));
        end
    end

    methods (Test)
        function qualityEquationAndFloor(testCase)
            ref = struct("VRef", 10, "CRef", 0.2, "TClip", 0.1);
            [q, f] = isr.qualityScore([10 5 0], [0.2 0.1 0], [0 0.05 1], ref);
            testCase.verifyEqual(q(1), 1, "AbsTol", 1e-15);
            testCase.verifyEqual(q(2), (0.5 * 0.5 * 0.5)^(1/3), "AbsTol", 1e-15);
            testCase.verifyGreaterThan(q(3), 0);
            testCase.verifyEqual(f.sharpness(3), 1e-9, "AbsTol", 0);
            testCase.verifyEqual(f.exposure(3), 1e-9, "AbsTol", 0);
        end

        function classificationThresholdAndLegacySeparation(testCase)
            d = isr.monitorDecision([0.29 0.30 0.31], 0.30, 0.02, 1, 0.98, 0.9);
            testCase.verifyEqual(d.classPositive, [false true true]);
            testCase.verifyEqual(d.decisionMargin, [0.01 0 0.01], "AbsTol", 1e-15);
            testCase.verifyEqual(d.marginReject, [true true true]);
            testCase.verifyFalse(d.legacyApplicable);
            testCase.verifyEqual(d.legacyConfidence, [0.71 0.70 0.69], "AbsTol", 1e-15);

            legacy = isr.monitorDecision([0.1 0.5 0.9], 0.5, 0.4, 1, 0.98, 0.9);
            testCase.verifyTrue(legacy.legacyApplicable);
            testCase.verifyEqual(legacy.legacyConfidence, [0.9 0.5 0.9], "AbsTol", 1e-15);
        end

        function observationConsumedOnce(testCase)
            cfg = coreConfig();
            obs = coreObservation(1, 1.0, 0.9);
            [state, first] = isr.policyStep([], obs, cfg);
            [state, second] = isr.policyStep(state, obs, cfg);
            testCase.verifyTrue(first.consumed);
            testCase.verifyTrue(first.audit);
            testCase.verifyFalse(second.consumed);
            testCase.verifyFalse(second.audit);
            testCase.verifyEqual(state.consumedCount, uint32(1));
            testCase.verifyEqual(state.auditCount, uint32(1));
        end

        function auditAlwaysForAcceptedAndRejected(testCase)
            cfg = coreConfig();
            cfg.marginMin = 0.05;
            accepted = coreObservation(1, 1.0, 0.1);
            rejected = coreObservation(2, 0.5, 0.5);
            [state, a] = isr.policyStep([], accepted, cfg);
            [~, r] = isr.policyStep(state, rejected, cfg);
            testCase.verifyTrue(a.audit);
            testCase.verifyTrue(r.audit);
            testCase.verifyEqual(a.transition, "ACCEPT_NEGATIVE");
            testCase.verifyEqual(r.transition, "REOBSERVE");
        end

        function bestQualityTupleIsNotSynthetic(testCase)
            cfg = coreConfig();
            cfg.qMin = 0.95;
            cfg.marginMin = 0;
            cfg.NMax = uint16(1);
            first = coreObservation(1, 0.40, 0.99);
            second = coreObservation(2, 0.80, 0.10);
            [state, one] = isr.policyStep([], first, cfg);
            [~, two] = isr.policyStep(state, second, cfg);
            testCase.verifyEqual(one.transition, "REOBSERVE");
            testCase.verifyEqual(two.transition, "ESCALATE");
            testCase.verifyTrue(two.selectedValid);
            testCase.verifyEqual(two.selectedObsId, uint64(2));
            testCase.verifyEqual(two.selectedQ, 0.80, "AbsTol", 0);
            testCase.verifyEqual(two.selectedScore, 0.10, "AbsTol", 0);
            testCase.verifyNotEqual(two.selectedScore, 0.99); % independent maxima forbidden
        end

        function uncommittedFrameNeverBecomesTheRetainedTuple(testCase)
            % Regression, 2026-08-12.  The best tuple used to be updated
            % before storageOk was tested, so the highest-q frame of an
            % episode could be one whose durable commit failed, and the
            % selection then named a record that is not in the store.
            % The three-frame sequence below is the shortest witness.
            cfg = coreConfig();
            frames = [ ...
                struct("id", uint64(1), "q", 0.990, "ok", true), ...
                struct("id", uint64(2), "q", 0.995, "ok", false), ...
                struct("id", uint64(3), "q", 0.985, "ok", true)];
            state = [];
            outs = cell(1, 3);
            for k = 1:3
                obs = coreObservation(frames(k).id, frames(k).q, 0.999);
                obs.storageOk = frames(k).ok;
                [state, outs{k}] = isr.policyStep(state, obs, cfg);
            end
            testCase.verifyEqual(outs{2}.transition, "STORAGE_RETRY");
            testCase.verifyFalse(outs{2}.selectedValid);
            testCase.verifyTrue(outs{3}.selectedValid);
            testCase.verifyEqual(outs{3}.selectedObsId, uint64(3));
            testCase.verifyNotEqual(outs{3}.selectedObsId, uint64(2));
            testCase.verifyEqual(outs{3}.selectedQ, 0.985, "AbsTol", 0);
        end

        function everySelectionNamesACommittedObservation(testCase)
            % The invariant the witness above violates, swept over sequences
            % that mix capture failures, commit failures and re-observation.
            cfg = coreConfig();
            cfg.qMin = 0.90;
            cfg.marginMin = 0.30;
            rng(20260812, "twister");
            for trial = 1:400
                state = [];
                committed = false(1, 24);
                for k = 1:24
                    obs = coreObservation(k, rand(), rand());
                    obs.obsValid = rand() > 0.10;
                    obs.storageOk = rand() > 0.25;
                    obs.metadataOk = rand() > 0.15;
                    [state, out] = isr.policyStep(state, obs, cfg);
                    if out.imageRetained
                        committed(k) = true;
                    end
                    if out.selectedValid
                        sel = double(out.selectedObsId);
                        testCase.verifyGreaterThan(sel, 0);
                        testCase.verifyTrue(committed(sel), sprintf( ...
                            "trial %d step %d selected uncommitted id %d", ...
                            trial, k, sel));
                    end
                    if out.safeTermination || out.completed
                        break
                    end
                end
            end
        end

        function retryCounterSaturates(testCase)
            cfg = coreConfig();
            cfg.qMin = 0.99;
            cfg.marginMin = 0;
            cfg.NMax = uint16(2);
            state = [];
            observed = zeros(1, 3, "uint16");
            transitions = strings(1, 3);
            for k = 1:3
                [state, out] = isr.policyStep(state, coreObservation(k, 0.1, 0.9), cfg);
                observed(k) = out.retryCount;
                transitions(k) = out.transition;
            end
            testCase.verifyLessThanOrEqual(max(observed), cfg.NMax);
            testCase.verifyEqual(transitions, ["REOBSERVE" "REOBSERVE" "ESCALATE"]);
        end

        function ackHasPriorityOverTimeout(testCase)
            qcfg = struct("QMax", uint16(2), "AMax", uint16(3));
            [state, ~] = isr.queueStep([], uint64(10), true, false, false, true, qcfg);
            [state, out] = isr.queueStep(state, uint64(0), false, true, true, false, qcfg);
            testCase.verifyTrue(out.ackProcessed);
            testCase.verifyTrue(out.timeoutIgnoredByAck);
            testCase.verifyFalse(out.timeoutProcessed);
            testCase.verifyEqual(out.dequeuedId, uint64(10));
            testCase.verifyEqual(out.queueLen, uint16(0));
            testCase.verifyEqual(state.retry, uint16(0));
        end

        function queueIsBoundedAndPreservesOldest(testCase)
            qcfg = struct("QMax", uint16(2), "AMax", uint16(3));
            state = [];
            [state, ~] = isr.queueStep(state, uint64(1), true, false, false, false, qcfg);
            [state, ~] = isr.queueStep(state, uint64(2), true, false, false, false, qcfg);
            [state, out] = isr.queueStep(state, uint64(3), true, false, false, false, qcfg);
            testCase.verifyTrue(out.overflow);
            testCase.verifyEqual(out.queueLen, uint16(2));
            testCase.verifyEqual(state.items, uint64([1 2]));
            testCase.verifyEqual(state.overflowCount, uint32(1));
        end
    end
end

function cfg = coreConfig()
cfg = struct("qMin", 0.98, "delta", 0.5, "marginMin", 0, ...
    "legacyTau", 0.998244, "NMax", uint16(2), ...
    "CMax", uint16(3), "SMax", uint16(3));
end

function obs = coreObservation(id, q, score)
obs = struct("id", uint64(id), "qImage", q, "score", score, ...
    "obsValid", true, "storageOk", true, "metadataOk", true, ...
    "configValid", true, "planComplete", false);
end
