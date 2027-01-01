#[derive(Clone, Debug, PartialEq)]
pub enum Token {
    Num(i64),
    Plus,
    Minus,
    Star,
    Slash,
    Percent,
    LParen,
    RParen,
}

pub fn tokenize(input: &str) -> Result<Vec<Token>, String> {
    let bytes = input.as_bytes();
    let mut tokens: Vec<Token> = Vec::new();
    let mut i: usize = 0;

    while i < bytes.len() {
        let b = bytes[i];
        if b == b' ' || b == b'\t' || b == b'\r' || b == b'\n' {
            i += 1;
        } else if b == b'+' {
            tokens.push(Token::Plus);
            i += 1;
        } else if b == b'-' {
            tokens.push(Token::Minus);
            i += 1;
        } else if b == b'*' {
            tokens.push(Token::Star);
            i += 1;
        } else if b == b'/' {
            tokens.push(Token::Slash);
            i += 1;
        } else if b == b'%' {
            tokens.push(Token::Percent);
            i += 1;
        } else if b == b'(' {
            tokens.push(Token::LParen);
            i += 1;
        } else if b == b')' {
            tokens.push(Token::RParen);
            i += 1;
        } else if b >= b'0' && b <= b'9' {
            let mut val: i64 = 0;
            while i < bytes.len() && bytes[i] >= b'0' && bytes[i] <= b'9' {
                let d = (bytes[i] - b'0') as i64;
                val = match val.checked_mul(10) {
                    Some(v) => v,
                    None => return Err(String::from("integer overflow")),
                };
                val = match val.checked_add(d) {
                    Some(v) => v,
                    None => return Err(String::from("integer overflow")),
                };
                i += 1;
            }
            tokens.push(Token::Num(val));
        } else {
            return Err(format!("unexpected character at {}", i));
        }
    }

    Ok(tokens)
}
