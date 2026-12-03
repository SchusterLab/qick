"""Mutants of the f t regrouping after build L (note §16.5): cross terms registered apart
(m1r, m2r), one added to the low product (ft_a) and one to the phase (ft_b), and the
no-ramps n_phi1 sum (ppd3, ppd4, pp5).

Uses the runner of mut_step5.py (core mutants on the check_rtl.py schedule in CORE_WORK,
then the drop-in differential bench in TZ_WORK, whose large TZ_LOAD reaches the cross
terms' high time bits).

    python mut_step6.py CORE_WORK TZ_WORK [NAME ...]
"""
import mut_step5 as m5
m2 = m5.m2
CORE = m2.CORE
m2.ARGUED = set()
m2.M = [
    ("m1_bits", CORE, "m1r <= m1[14:0];", "m1r <= {m1[13:0], 1'b0};"),
    ("m2_bits", CORE, "m2r <= m2[14:0];", "m2r <= m2[15:1];"),
    ("fta_term", CORE, "ft_a <= m0r[31:0] + {m1r, 17'd0};", "ft_a <= m0r[31:0] + {m2r, 17'd0};"),
    ("fta_shift", CORE, "ft_a <= m0r[31:0] + {m1r, 17'd0};", "ft_a <= m0r[31:0] + {m1r, 16'd0};"),
    ("ftb_phase", CORE, "ft_b <= phd3 + {m2r, 17'd0};", "ft_b <= phd2 + {m2r, 17'd0};"),
    ("ftb_term", CORE, "ft_b <= phd3 + {m2r, 17'd0};", "ft_b <= phd3;"),
    ("phi_sum", CORE, "phi_n5 <= ft_a + ft_b;", "phi_n5 <= ft_a - ft_b;"),
    ("pp_pinc", CORE, "ppd3 <= phd2 + (pinc2 << 4);", "ppd3 <= phd2 + (pinc2 << 3);"),
    ("pp_stage", CORE, "wire [31:0] pinc2 = pk[2][", "wire [31:0] pinc2 = pk[3]["),
    ("pp_term", CORE, "ppd4 <= ppd3 + {m2r, 17'd0};", "ppd4 <= ppd3 + {m1r, 17'd0};"),
    ("pp_sum", CORE, "pp5 <= ft_a + ppd4;", "pp5 <= ft_b + ppd4;"),
]

if __name__ == "__main__":
    m2.main()
