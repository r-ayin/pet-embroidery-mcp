//! PES/PEC binary core: full non-truncated PES v1 writer plus structural parser.

pub mod model;
pub mod palette;
pub mod pec;
pub mod pes;

pub use model::{Command, Pattern, Stitch, Thread};
pub use pec::{encode_pec, pec_color_index};
pub use pes::{parse_pes, write_pes_v1, PesError, PesInfo};
