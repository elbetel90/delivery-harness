-- The virtual time each order arrived; a change order's is when its new rules start.
ALTER TABLE orders ADD COLUMN virtual_now TEXT;
