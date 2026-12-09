// Description: 
// BUFFER block is a FSM that receives an input stream of samples (din), and controls the interface to a memory to capture and store them.
// Capturing is initiated by an external trigger after the buffer has been enabled. Number of captured samples and address where to store them are configurable.
// When number of captured samples is reached, it can be triggered again.
//
// Parameters: 
// N: memory depth as 2**N; B: memory data width

// Data is I,Q.
// I: lower B bits.
// Q: upper B bits.
module buffer (
	// Reset and clock.
	rstn		,
	clk			,

	// Trigger input.
	trigger_i	,

	// Data input.
	din_valid_i	,
	din_i		,

	// Memory interface.
	mem_we_o	,
	mem_addr_o	,
	mem_di_o	,

	// Registers.
	START_REG	,
	ADDR_REG	,
	LEN_REG		,

	// Status (sticky, cleared when the buffer is armed).
	lost_o		,
	wrap_o
	);

////////////////
// Parameters //
////////////////
// Memory depth.
parameter N = 10;

// Number of bits.
parameter B = 16;

///////////
// Ports //
///////////
input				rstn;
input				clk;

input				trigger_i;

input				din_valid_i;
input	[2*B-1:0]	din_i;

output				mem_we_o;
output	[N-1:0]		mem_addr_o;
output 	[2*B-1:0]	mem_di_o;

input				START_REG;
input	[N-1:0]		ADDR_REG;
input	[N-1:0]		LEN_REG;
output				lost_o;
output				wrap_o;

//////////////////////
// Internal signals //
//////////////////////
// States.
typedef enum	{	INIT_ST			,
					START_ST		,
					TRIGGER_ST		,
					MEMW_ST			,
					WAIT_TRIGGER_ST
				} state_t;

// State register.
(* fsm_encoding = "one_hot" *) state_t state;

reg			start_state;
reg			trigger_state;
reg			memw_state;

// Counter.
reg			[N-1:0]		cnt;

// Registers.
reg			[N-1:0]		addr_r;
reg			[N-1:0]		len_r;

// Status: trigger ignored while busy; sample overwritten since arming.
reg						trigger_r;
reg						lost_r;
reg			[N-1:0]		wcnt;
reg						full_r;
reg						wrap_r;

//////////////////
// Architecture //
//////////////////

// Registers.
always @(posedge clk) begin
	if (~rstn) begin
		// State register.
		state 	<= INIT_ST;

		// Counter.
		cnt		<= 0;

		// Registers.
		addr_r	<= 0;
		len_r	<= 0;
	end
	else begin
		// State register.
		case (state)
			INIT_ST:
				state <= START_ST;

			START_ST:
				if ( START_REG == 1'b1)
					state <= TRIGGER_ST;

			TRIGGER_ST:
				if ( START_REG == 1'b0 ) 
					state <= START_ST;
				else if ( trigger_i == 1'b1 )
					state <= MEMW_ST;

			MEMW_ST:
				if ( cnt == len_r && din_valid_i == 1'b1 )
					state <= WAIT_TRIGGER_ST;

			WAIT_TRIGGER_ST:
				if ( START_REG == 1'b0 )
					state <= START_ST;
				else if ( trigger_i == 1'b0 ) begin
					state <= TRIGGER_ST;
				end
		endcase

		// Counter.
		if ( memw_state == 1'b1 ) begin
			if (din_valid_i == 1'b1)
				cnt	<= cnt + 1;
		end
		else begin
			cnt <= 0;
		end

		// Registers.
		if ( start_state == 1'b1 ) begin
			addr_r	<= ADDR_REG;
			len_r	<= LEN_REG - 1;
		end
		else if ( memw_state == 1'b1 && din_valid_i == 1'b1) begin
			addr_r	<= addr_r + 1;
		end
	end
end 

// Status. Cleared when the buffer is armed (START_ST with START_REG = 1);
// held while it is disarmed, so it can be read after the run.
always @(posedge clk) begin
	if (~rstn) begin
		trigger_r	<= 1'b0;
		lost_r		<= 1'b0;
		wcnt		<= 0;
		full_r		<= 1'b0;
		wrap_r		<= 1'b0;
	end
	else begin
		trigger_r	<= trigger_i;

		if ( start_state == 1'b1 && START_REG == 1'b1 ) begin
			lost_r	<= 1'b0;
			wcnt	<= 0;
			full_r	<= 1'b0;
			wrap_r	<= 1'b0;
		end
		else begin
			// A trigger that rises while a window is still being written
			// is ignored by the FSM above.
			if ( trigger_i == 1'b1 && trigger_r == 1'b0 &&
				 ( memw_state == 1'b1 || state == WAIT_TRIGGER_ST ) )
				lost_r	<= 1'b1;

			// 2**N samples written: the next write overwrites one written since arming.
			if ( mem_we_o == 1'b1 ) begin
				wcnt	<= wcnt + 1;
				if ( &wcnt )
					full_r	<= 1'b1;
				if ( full_r == 1'b1 )
					wrap_r	<= 1'b1;
			end
		end
	end
end

// FSM outputs.
always_comb	begin
	// Default.
	start_state		= 0;
	trigger_state	= 0;
	memw_state		= 0;

	case (state)
		//INIT_ST:

		START_ST:
			start_state		= 1'b1;

		TRIGGER_ST:
			trigger_state	= 1'b1;

		MEMW_ST:
			memw_state		= 1'b1;

		//WAIT_TRIGGER_ST:
	endcase
end

// Assign outputs.
assign mem_we_o		= memw_state & din_valid_i;
assign mem_addr_o	= addr_r;
assign mem_di_o		= din_i;
assign lost_o		= lost_r;
assign wrap_o		= wrap_r;

endmodule

