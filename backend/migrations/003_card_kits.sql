-- Physical bead color-card kits handed to the photography and incoming-QC posts.
-- Eligibility is derived from an approved run: training beads inside the original
-- retained-sample tolerance line (swatch_distance <= reserve_new_card_at).
CREATE TABLE card_beads (
    run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    bead_id text NOT NULL,
    group_id text NOT NULL,
    swatch_distance double precision NOT NULL CHECK (swatch_distance >= 0),
    is_training boolean NOT NULL,
    eligible boolean NOT NULL,
    status text NOT NULL DEFAULT 'available'
        CHECK (status IN ('available','reserved','issued','damaged')),
    PRIMARY KEY (run_id, bead_id)
);

-- One claim per post per approved run. confirmation_seq orders concurrent claims.
CREATE TABLE card_claims (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    station text NOT NULL CHECK (station IN ('photography','incoming_qc')),
    request_key text,
    confirmation_seq integer NOT NULL GENERATED ALWAYS AS IDENTITY,
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','fulfilled','stopped')),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, station),
    UNIQUE (created_by, request_key)
);

-- A claimed bead line. One line per (claim, group); a short group has no bead.
CREATE TABLE card_claim_lines (
    claim_id uuid NOT NULL REFERENCES card_claims(id) ON DELETE CASCADE,
    run_id uuid NOT NULL,
    group_id text NOT NULL,
    bead_id text,
    swatch_distance double precision CHECK (swatch_distance IS NULL OR swatch_distance >= 0),
    state text NOT NULL CHECK (state IN ('issued','short')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (claim_id, group_id),
    -- A short line carries no bead; an issued line must reference a pool bead.
    CHECK ((state = 'short') = (bead_id IS NULL)),
    CHECK (bead_id IS NULL OR swatch_distance IS NOT NULL),
    FOREIGN KEY (run_id, bead_id) REFERENCES card_beads(run_id, bead_id)
);

-- Only eligible, non-damaged training beads may back an issued line. A
-- deferrable constraint trigger validates at commit, after a damage re-plan has
-- deleted the old line referencing the damaged bead and inserted its replacement.
CREATE OR REPLACE FUNCTION card_line_bead_eligible() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM card_claim_lines l
        JOIN card_beads b ON b.run_id = l.run_id AND b.bead_id = l.bead_id
        WHERE l.bead_id IS NOT NULL
          AND (NOT b.eligible OR NOT b.is_training OR b.status = 'damaged')
    ) THEN
        RAISE EXCEPTION 'Card lines must reference eligible, non-damaged training beads';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER card_line_bead_eligible_trg
AFTER INSERT OR UPDATE ON card_claim_lines
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION card_line_bead_eligible();

CREATE TABLE card_damage_reports (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    bead_id text NOT NULL,
    reporter_id uuid REFERENCES users(id),
    note text NOT NULL CHECK (char_length(note) BETWEEN 4 AND 600),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, bead_id),
    FOREIGN KEY (run_id, bead_id) REFERENCES card_beads(run_id, bead_id)
);

CREATE INDEX card_beads_pool ON card_beads (run_id, group_id, swatch_distance, bead_id)
    WHERE eligible AND status IN ('available','reserved');
CREATE INDEX card_claims_run ON card_claims (run_id, confirmation_seq);
-- A physical bead can be issued to at most one post: the two kits never share beads.
CREATE UNIQUE INDEX card_lines_one_bead ON card_claim_lines (run_id, bead_id)
    WHERE bead_id IS NOT NULL;
