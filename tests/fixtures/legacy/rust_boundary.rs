//! Sanitized boundary fixture for offline benchmark compatibility tests.

#[derive(Debug)]
struct ΔRecord {
    /// Unicode and attributes must remain attached to this item.
    value: String,
}

/// Return the record after a multiline body.
#[inline]
fn make_record(
    value: String,
) -> ΔRecord {
    ΔRecord {
        value,
    }
}

// The final line intentionally ends with a newline.
