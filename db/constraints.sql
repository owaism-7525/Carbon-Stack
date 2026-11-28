-- Rules the DBML cannot express. Applied after schema.sql.

-- ---------- Ledger ----------
ALTER TABLE journal_lines ADD CONSTRAINT journal_line_one_sided
  CHECK ((debit = 0 AND credit > 0) OR (credit = 0 AND debit > 0));

-- Every journal entry must balance. Checked at COMMIT, so all lines of an entry can be inserted first.
CREATE FUNCTION check_journal_balanced() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE diff numeric;
BEGIN
  SELECT COALESCE(SUM(debit), 0) - COALESCE(SUM(credit), 0) INTO diff
    FROM journal_lines WHERE entry_id = NEW.entry_id;
  IF diff <> 0 THEN
    RAISE EXCEPTION 'journal entry % is unbalanced by %', NEW.entry_id, diff USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER journal_balanced
  AFTER INSERT OR UPDATE ON journal_lines
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION check_journal_balanced();

-- Append-only tables: corrections are new rows, never edits.
CREATE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '23514';
END $$;

CREATE TRIGGER order_events_append_only BEFORE UPDATE OR DELETE ON order_events
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER audit_logs_append_only BEFORE UPDATE OR DELETE ON audit_logs
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER registry_events_append_only BEFORE UPDATE OR DELETE ON registry_events
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER journal_entries_append_only BEFORE UPDATE OR DELETE ON journal_entries
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER journal_lines_append_only BEFORE UPDATE OR DELETE ON journal_lines
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------- Quantity and supply sanity ----------
ALTER TABLE listings ADD CONSTRAINT listing_available_nonneg CHECK (available_t >= 0);
ALTER TABLE orders ADD CONSTRAINT order_qty_positive CHECK (qty_t > 0);
ALTER TABLE serial_allocations ADD CONSTRAINT alloc_qty_positive CHECK (qty_t > 0);
ALTER TABLE token_series ADD CONSTRAINT token_burn_within_mint CHECK (burned_units <= minted_units);

-- ---------- Order state machine ----------
CREATE TABLE order_transitions (
  from_status order_status NOT NULL,
  to_status   order_status NOT NULL,
  PRIMARY KEY (from_status, to_status)
);
INSERT INTO order_transitions VALUES
  ('created', 'paid'),
  ('created', 'failed'),
  ('paid', 'locked'),
  ('paid', 'failed'),
  ('locked', 'retire_requested'),
  ('locked', 'failed'),
  ('retire_requested', 'retire_verified'),
  ('retire_requested', 'failed'),
  ('retire_verified', 'burned'),              -- token lane
  ('retire_verified', 'certificate_issued'),  -- retire-first lane
  ('burned', 'certificate_issued'),
  ('certificate_issued', 'released'),
  ('failed', 'refunded');

-- The only way to change orders.status. Locks the row, checks the move, writes the event.
CREATE FUNCTION transition_order(p_order uuid, p_to order_status, p_actor text, p_detail jsonb DEFAULT NULL)
RETURNS order_status LANGUAGE plpgsql AS $$
DECLARE cur order_status;
BEGIN
  SELECT status INTO cur FROM orders WHERE id = p_order FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'order % not found', p_order;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM order_transitions WHERE from_status = cur AND to_status = p_to) THEN
    RAISE EXCEPTION 'illegal order transition % -> %', cur, p_to USING ERRCODE = '23514';
  END IF;
  PERFORM set_config('carbonstack.in_transition', '1', true);
  UPDATE orders SET status = p_to, updated_at = now() WHERE id = p_order;
  PERFORM set_config('carbonstack.in_transition', '', true);
  INSERT INTO order_events (order_id, from_status, to_status, actor, detail)
    VALUES (p_order, cur, p_to, p_actor, p_detail);
  RETURN p_to;
END $$;

CREATE FUNCTION guard_order_status() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'created' THEN
      RAISE EXCEPTION 'new orders must start as created' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.status IS DISTINCT FROM OLD.status
     AND COALESCE(current_setting('carbonstack.in_transition', true), '') <> '1' THEN
    RAISE EXCEPTION 'orders.status can only change through transition_order()' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER orders_status_guard BEFORE INSERT OR UPDATE ON orders
  FOR EACH ROW EXECUTE FUNCTION guard_order_status();

-- ---------- Programmes ----------
ALTER TABLE programme_pledges ADD CONSTRAINT pledge_min_step
  CHECK (qty_t >= 0.01 AND qty_t * 100 = trunc(qty_t * 100));
ALTER TABLE programme_pledges ADD CONSTRAINT pledge_covered_needs_retirement
  CHECK (status <> 'covered' OR (order_id IS NOT NULL AND retirement_event_id IS NOT NULL));

ALTER TABLE programme_pledges ADD CONSTRAINT pledge_refunded_needs_batch
  CHECK (status <> 'refunded' OR refund_batch_id IS NOT NULL);

-- The shares attached to one retirement can never add up to more than the tonnes retired.
CREATE FUNCTION check_share_sum() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE shares numeric; retired numeric;
BEGIN
  IF NEW.order_id IS NULL OR NEW.status = 'refunded' THEN RETURN NEW; END IF;
  SELECT COALESCE(SUM(qty_t), 0) INTO shares FROM programme_pledges
   WHERE order_id = NEW.order_id AND status IN ('pledged', 'covered');
  SELECT qty_t INTO retired FROM orders WHERE id = NEW.order_id;
  IF shares > retired THEN
    RAISE EXCEPTION 'shares (% t) would exceed the retirement (% t) for order %', shares, retired, NEW.order_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER pledge_share_sum AFTER INSERT OR UPDATE ON programme_pledges
  FOR EACH ROW EXECUTE FUNCTION check_share_sum();
